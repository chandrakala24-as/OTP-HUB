"""Expiry Manager: the Redis keys that hold live codes, all with built-in TTLs.

Every key below expires on its own, so Redis never needs cleaning. The `sweep_expired` job
(Celery Beat, every minute) marks requests whose code ran out unused as "expired" in the logs;
status queries already show them as expired, because they compare `expires_at` with the clock.

    otp:{app}:{purpose}:{user}            code hash + request_id            rule TTL
    otp:{app}:{purpose}:{user}:attempts   wrong-attempt count               rule TTL
    otp:{app}:{purpose}:{user}:cooldown   resend block                      resend wait
    otp:{app}:{purpose}:{user}:lock       lockout after too many attempts   15 min
    otp:{app}:{purpose}:{user}:delivery   sealed delivery plan (fallback)   rule TTL
    otpx:{request_id}                     request index -> the otp: key     rule TTL
    devp:{device}:{request_id}            code sealed to one device         rule TTL
    inbox:{app}:{user}:{request_id}       encrypted code for the app inbox  rule TTL
    inboxi:{app}:{user}                   index of the user's inbox codes   1 hour
    rl:ip:{ip} / rl:dest:{hash} / ...     send counters                     1 hour

{user} is an HMAC of (app, user_ref), never the raw user_ref, phone or email.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import redis


@dataclass(frozen=True)
class OtpKeys:
    app_id: str
    purpose: str
    user_key: str

    @property
    def base(self) -> str:
        return f"otp:{self.app_id}:{self.purpose}:{self.user_key}"

    @property
    def code(self) -> str:
        return self.base

    @property
    def attempts(self) -> str:
        return f"{self.base}:attempts"

    @property
    def cooldown(self) -> str:
        return f"{self.base}:cooldown"

    @property
    def lock(self) -> str:
        return f"{self.base}:lock"

    @property
    def delivery(self) -> str:
        return f"{self.base}:delivery"

    @property
    def sends(self) -> str:
        return f"rl:user:{self.app_id}:{self.purpose}:{self.user_key}"

    @classmethod
    def parse(cls, base: str) -> "OtpKeys":
        prefix, app_id, purpose, user_key = base.split(":", 3)
        if prefix != "otp":
            raise ValueError("not an otp key")
        return cls(app_id=app_id, purpose=purpose, user_key=user_key)


def request_index_key(request_id: str) -> str:
    return f"otpx:{request_id}"


def device_pending_key(device_id: str, request_id: str) -> str:
    return f"devp:{device_id}:{request_id}"


def device_pending_index_key(device_id: str) -> str:
    return f"devpi:{device_id}"


def inbox_key(app_id: str, user_key: str, request_id: str) -> str:
    return f"inbox:{app_id}:{user_key}:{request_id}"


def inbox_index_key(app_id: str, user_key: str) -> str:
    return f"inboxi:{app_id}:{user_key}"


@dataclass
class CodeRecord:
    hash: str
    request_id: str
    expires_at: int  # unix seconds
    devices: list[str] = field(default_factory=list)
    # The app's id for the user. Lets a verification by request_id run on Redis alone, and names
    # the user on the lock record (the dashboard's "Blocked users" page).
    user_ref: str | None = None

    def dumps(self) -> str:
        data: dict[str, Any] = {"h": self.hash, "rid": self.request_id, "exp": self.expires_at, "dev": self.devices}
        if self.user_ref is not None:
            data["u"] = self.user_ref
        return json.dumps(data)

    @classmethod
    def loads(cls, raw: str | bytes) -> "CodeRecord":
        data: dict[str, Any] = json.loads(raw)
        return cls(
            hash=data["h"],
            request_id=data["rid"],
            expires_at=int(data["exp"]),
            devices=list(data.get("dev", [])),
            user_ref=data.get("u"),
        )


def code_copies(keys: OtpKeys, record: CodeRecord) -> list[str]:
    """Every other place a live code waits for its user: device queues and the app inbox."""
    return [
        request_index_key(record.request_id),
        inbox_key(keys.app_id, keys.user_key, record.request_id),
        *[device_pending_key(d, record.request_id) for d in record.devices],
    ]


def ttl_seconds(r: redis.Redis, key: str) -> int:
    """Remaining TTL in whole seconds (0 if missing or no TTL)."""
    return max(int(r.ttl(key)), 0)


def delete_code(r: redis.Redis, keys: OtpKeys, record: CodeRecord | None) -> None:
    """Remove a live code and everything tied to it (used on verify, lockout and replace)."""
    names = [keys.code, keys.attempts, keys.delivery]
    if record is None:
        raw = r.get(keys.code)
        record = CodeRecord.loads(raw) if raw else None
    if record is not None:
        names.extend(code_copies(keys, record))
    r.delete(*names)
