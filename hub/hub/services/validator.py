"""OTP Validator: checks the code the user typed.

- Constant-time comparison of HMACs (`hmac.compare_digest`).
- Single use: a correct code is deleted atomically (WATCH/MULTI), so two parallel
  verifications can't both succeed.
- Every attempt is counted *before* comparing, so parallel guesses can't exceed the limit.
- Too many wrong attempts deletes the code and locks the user + purpose for 15 minutes.
- Unknown users go through exactly the same steps (attempt counter, lockout, a dummy HMAC),
  so the response never reveals whether a user or code exists.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import redis
from django.conf import settings
from redis.exceptions import WatchError

from ..crypto import constant_time_equals, get_crypto
from ..redisconn import get_redis
from ..rules import CODE_LENGTH, ValidityRule
from .expiry import CodeRecord, OtpKeys, code_copies, delete_code

_DUMMY_REQUEST = "00000000-0000-0000-0000-000000000000"


@dataclass
class Outcome:
    valid: bool
    reason: str  # verified | invalid | expired | locked
    request_id: str | None = None
    attempts_left: int | None = None
    retry_after: int | None = None
    # Audit info for the logs (not returned to the caller):
    audit_request_id: str | None = None
    audit_events: list[str] = field(default_factory=list)
    attempts_used: int | None = None

    def response(self) -> dict[str, object]:
        """What the company app gets back: no empty fields."""
        body = {
            "valid": self.valid,
            "reason": self.reason,
            "request_id": self.request_id,
            "attempts_left": self.attempts_left,
            "retry_after": self.retry_after,
        }
        return {k: v for k, v in body.items() if v is not None}


def looks_like_code(code: str) -> bool:
    return len(code) == CODE_LENGTH and code.isascii() and code.isdigit()


def lock_remaining(r: redis.Redis, keys: OtpKeys) -> int:
    ttl = r.ttl(keys.lock)
    if ttl == -1:  # a lock without TTL should never exist; treat as the full lockout
        return 1
    return max(int(ttl), 0)


def count_attempt(r: redis.Redis, keys: OtpKeys, rule: ValidityRule) -> int:
    pipe = r.pipeline(transaction=True)
    pipe.set(keys.attempts, 0, ex=rule.ttl_seconds, nx=True)
    pipe.incr(keys.attempts)
    _, attempts = pipe.execute()
    return int(attempts)


def apply_lock(keys: OtpKeys, record: CodeRecord | None, user_ref: str | None) -> int:
    r = get_redis()
    seconds = settings.LOCKOUT_SECONDS
    delete_code(r, keys, record)
    r.set(
        keys.lock,
        json.dumps({"user_ref": user_ref, "locked_at": int(time.time()), "request_id": record.request_id if record else None}),
        ex=seconds,
    )
    return seconds


def consume(r: redis.Redis, keys: OtpKeys, record: CodeRecord) -> bool:
    """Delete the code only if it is still the same one we compared against."""
    with r.pipeline(transaction=True) as pipe:
        try:
            pipe.watch(keys.code)
            current = pipe.get(keys.code)
            if current is None or CodeRecord.loads(current).request_id != record.request_id:
                pipe.unwatch()
                return False
            pipe.multi()
            pipe.delete(keys.code, keys.attempts, keys.delivery, *code_copies(keys, record))
            pipe.execute()
            return True
        except WatchError:
            return False


def check_code(
    keys: OtpKeys,
    rule: ValidityRule,
    code: str,
    *,
    user_ref: str | None,
    expected_request_id: str | None = None,
) -> Outcome:
    r = get_redis()
    crypto = get_crypto()
    remaining = lock_remaining(r, keys)
    if remaining:
        return Outcome(False, "locked", retry_after=remaining, attempts_left=0)

    attempts = count_attempt(r, keys, rule)
    if attempts > rule.max_attempts:
        seconds = apply_lock(keys, None, user_ref)
        return Outcome(False, "locked", retry_after=seconds, attempts_left=0)

    raw = r.get(keys.code)
    record = CodeRecord.loads(raw) if raw else None
    if record and expected_request_id and record.request_id != expected_request_id:
        record = None  # an older, replaced request: never accepted

    if record is not None and looks_like_code(code):
        matches = constant_time_equals(crypto.hash_code(record.request_id, code), record.hash)
    else:
        # Same work as a real comparison, so timing doesn't reveal whether a code exists.
        constant_time_equals(crypto.hash_code(_DUMMY_REQUEST, code), "0" * 64)
        matches = False

    if matches and record is not None:
        if consume(r, keys, record):
            return Outcome(
                True, "verified", request_id=record.request_id,
                audit_request_id=record.request_id, audit_events=["verified"], attempts_used=attempts,
            )
        return Outcome(False, "invalid", attempts_left=max(rule.max_attempts - attempts, 0))

    audit_id = record.request_id if record else None
    if attempts >= rule.max_attempts:
        seconds = apply_lock(keys, record, user_ref)
        return Outcome(
            False, "locked", retry_after=seconds, attempts_left=0,
            audit_request_id=audit_id, audit_events=["failed", "locked"], attempts_used=attempts,
        )
    return Outcome(
        False, "invalid", attempts_left=rule.max_attempts - attempts,
        audit_request_id=audit_id, audit_events=["failed"], attempts_used=attempts,
    )
