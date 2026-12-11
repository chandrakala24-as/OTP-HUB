"""Rate Limiter: blocks abuse and SMS-cost attacks.

Limits per destination, per IP and per app; the per-user-and-purpose hourly cap from the
validity rules; the resend cooldown; and the 15-minute lockout (enforced by the validator).
"""

from __future__ import annotations

from dataclasses import dataclass

import redis
from django.conf import settings

from ..errors import HubError
from ..models import ClientApp
from ..redisconn import get_redis
from ..rules import ValidityRule
from .expiry import OtpKeys

HOUR = 3600

_MESSAGES = {
    "user": "Too many codes requested for this user and purpose. Try again later.",
    "destination": "Too many codes sent to this destination. Try again later.",
    "ip": "Too many requests from this IP address. Try again later.",
    "app": "This app has reached its hourly sending limit.",
}


@dataclass(frozen=True)
class Hit:
    allowed: bool
    count: int
    retry_after: int


def hit(r: redis.Redis, key: str, limit: int, window: int = HOUR) -> Hit:
    """Fixed-window counter: count this call and report whether it is within `limit`."""
    pipe = r.pipeline(transaction=True)
    pipe.set(key, 0, ex=window, nx=True)
    pipe.incr(key)
    pipe.ttl(key)
    _, count, ttl = pipe.execute()
    count = int(count)
    return Hit(allowed=count <= limit, count=count, retry_after=max(int(ttl), 1))


def _limited(scope: str, retry_after: int) -> HubError:
    return HubError(429, "rate_limited", _MESSAGES[scope], retry_after=retry_after, extra={"scope": scope})


def enforce_send_limits(
    app: ClientApp, keys: OtpKeys, rule: ValidityRule, destination_hash: str | None, client_ip: str | None
) -> None:
    """Count one send against every limit at once (one Redis round trip).

    A refused send is taken back off every counter, so it doesn't use up anyone's quota.
    """
    checks: list[tuple[str, str, int]] = [("user", keys.sends, rule.max_per_hour)]
    if destination_hash:  # app-inbox sends have no email or phone
        checks.append(("destination", f"rl:dest:{destination_hash[:40]}", settings.RL_DESTINATION_SENDS_PER_HOUR))
    if client_ip:
        checks.append(("ip", f"rl:ip:{client_ip}", settings.RL_IP_SENDS_PER_HOUR))
    checks.append(("app", f"rl:app:{app.id}", app.rate_limit_per_hour))

    r = get_redis()
    pipe = r.pipeline(transaction=True)
    for _, key, _ in checks:
        pipe.set(key, 0, ex=HOUR, nx=True)
        pipe.incr(key)
        pipe.ttl(key)
    results = pipe.execute()

    for index, (scope, _, limit) in enumerate(checks):
        count, ttl = int(results[index * 3 + 1]), int(results[index * 3 + 2])
        if count > limit:
            undo = r.pipeline(transaction=True)
            for _, key, _ in checks:
                undo.decr(key)
                undo.expire(key, HOUR, nx=True)  # never leave a counter without an expiry
            undo.execute()
            raise _limited(scope, max(ttl, 1))


def enforce_ip_limit(prefix: str, ip: str | None, limit: int) -> None:
    if not ip:
        return
    result = hit(get_redis(), f"rl:{prefix}:{ip}", limit)
    if not result.allowed:
        raise _limited("ip", result.retry_after)
