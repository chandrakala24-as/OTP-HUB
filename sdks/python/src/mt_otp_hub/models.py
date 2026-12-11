"""Typed results. Unknown fields from newer hub versions are ignored."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

Purpose = Literal["login", "signup", "password_reset", "payment", "gate_pass"]
Channel = Literal["push", "email", "sms", "whatsapp", "app"]
VerifyReason = Literal["verified", "invalid", "expired", "locked"]
RequestStatus = Literal["pending", "sent", "delivered", "verified", "failed", "expired", "locked", "cancelled"]


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


@dataclass(frozen=True)
class SendResult:
    """The code is on its way. Keep `request_id` to verify; it is not secret."""

    request_id: str
    channel_used: str  # "push", "email", "sms", "whatsapp" or "app": the first channel tried
    expires_in: int  # seconds until the code stops working
    resend_after: int  # seconds before "Resend" / "Send another way" may be offered

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "SendResult":
        return cls(data["request_id"], data["channel_used"], int(data["expires_in"]), int(data["resend_after"]))


@dataclass(frozen=True)
class VerifyResult:
    """`valid` is the only thing to act on. Unknown users get the same "invalid" answer."""

    valid: bool
    reason: VerifyReason
    request_id: str | None = None
    attempts_left: int | None = None
    retry_after: int | None = None  # set when reason == "locked"

    @property
    def locked(self) -> bool:
        return self.reason == "locked"

    @property
    def expired(self) -> bool:
        return self.reason == "expired"

    def __bool__(self) -> bool:
        return self.valid

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "VerifyResult":
        return cls(
            valid=bool(data["valid"]),
            reason=data["reason"],
            request_id=data.get("request_id"),
            attempts_left=data.get("attempts_left"),
            retry_after=data.get("retry_after"),
        )


@dataclass(frozen=True)
class Event:
    event: str
    channel: str | None
    created_at: datetime
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Status:
    request_id: str
    purpose: str
    status: RequestStatus
    channel_used: str | None
    created_at: datetime
    expires_at: datetime
    delivered_at: datetime | None
    verified_at: datetime | None
    events: list[Event]

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Status":
        return cls(
            request_id=data["request_id"],
            purpose=data["purpose"],
            status=data["status"],
            channel_used=data.get("channel_used"),
            created_at=_dt(data["created_at"]),  # type: ignore[arg-type]
            expires_at=_dt(data["expires_at"]),  # type: ignore[arg-type]
            delivered_at=_dt(data.get("delivered_at")),
            verified_at=_dt(data.get("verified_at")),
            events=[
                Event(e["event"], e.get("channel"), _dt(e["created_at"]), e.get("detail") or {})  # type: ignore[arg-type]
                for e in data.get("events", [])
            ],
        )


@dataclass(frozen=True)
class InboxCode:
    """A code waiting in your app's OTP section. Show it only to the signed-in user it belongs to."""

    request_id: str
    code: str = field(repr=False)  # kept out of repr() so it doesn't end up in logs
    purpose: str
    purpose_label: str
    message: str | None
    app_name: str
    created_at: int  # unix seconds
    expires_at: int  # unix seconds
    expires_in: int  # seconds left when the inbox was read

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "InboxCode":
        return cls(
            request_id=data["request_id"],
            code=data["code"],
            purpose=data["purpose"],
            purpose_label=data["purpose_label"],
            message=data.get("message"),
            app_name=data["app_name"],
            created_at=int(data["created_at"]),
            expires_at=int(data["expires_at"]),
            expires_in=int(data["expires_in"]),
        )


@dataclass(frozen=True)
class Inbox:
    """Live codes for one user, newest first. Count down from `server_time`, not your own clock."""

    codes: list[InboxCode]
    server_time: int

    def __iter__(self) -> Iterator[InboxCode]:
        return iter(self.codes)

    def __len__(self) -> int:
        return len(self.codes)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Inbox":
        return cls([InboxCode.from_json(c) for c in data.get("codes", [])], int(data["server_time"]))


@dataclass(frozen=True)
class Enrollment:
    """Show `enrollment_uri` as a QR code for the MT Authenticator. Single use."""

    enrollment_token: str
    enrollment_uri: str
    expires_in: int

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Enrollment":
        return cls(data["enrollment_token"], data["enrollment_uri"], int(data["expires_in"]))
