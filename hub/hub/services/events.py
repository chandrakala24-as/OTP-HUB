"""OTP Logs: the audit trail of every event. Never the code itself."""

from __future__ import annotations

import uuid
from typing import Any

from ..models import EVENT_TYPES, OtpEvent

_FORBIDDEN_DETAIL_KEYS = {"code", "otp", "api_key", "secret", "password"}


def _clean(detail: dict[str, Any] | None) -> dict[str, Any] | None:
    if not detail:
        return None
    leaked = _FORBIDDEN_DETAIL_KEYS & {k.lower() for k in detail}
    if leaked:
        raise ValueError(f"refusing to log sensitive fields: {sorted(leaked)}")
    return detail


def new_event(
    request_id: uuid.UUID | str,
    event: str,
    *,
    channel: str | None = None,
    ip: str | None = None,
    provider_ref: str | None = None,
    detail: dict[str, Any] | None = None,
) -> OtpEvent:
    """An unsaved event row (for bulk inserts)."""
    if event not in EVENT_TYPES:
        raise ValueError(f"unknown event type {event!r}")
    return OtpEvent(
        request_id=uuid.UUID(str(request_id)),
        event=event,
        channel=channel,
        ip=ip,
        provider_ref=(provider_ref or None) and provider_ref[:255],
        detail=_clean(detail),
    )


def log_event(request_id: uuid.UUID | str, event: str, **kwargs: Any) -> OtpEvent:
    row = new_event(request_id, event, **kwargs)
    row.save(force_insert=True)
    return row
