"""Delivery Tracker: records whether delivery worked (push acks, provider callbacks, expiry)."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from ..models import ACTIVE_STATUSES, OtpEvent, OtpRequest
from .events import log_event, new_event

log = logging.getLogger(__name__)


def _locked(request_id: str) -> OtpRequest | None:
    """The request row, locked until the surrounding transaction ends (PostgreSQL)."""
    try:
        pk = uuid.UUID(str(request_id))
    except ValueError:
        return None
    return OtpRequest.objects.select_for_update().filter(pk=pk).first()


def mark_sent(
    request_id: str, channel: str, *, provider: str, provider_ref: str | None, detail: dict[str, Any] | None = None
) -> None:
    with transaction.atomic():
        req = _locked(request_id)
        if req is None:
            return
        fields: list[str] = []
        if req.status == "pending":
            req.status = "sent"
            fields.append("status")
        if req.status in ("pending", "sent"):
            req.channel_used = channel
            fields.append("channel_used")
        if fields:
            req.save(update_fields=fields)
        log_event(req.id, "sent", channel=channel, provider_ref=provider_ref, detail={"provider": provider, **(detail or {})})


def mark_delivered(request_id: str, channel: str, *, detail: dict[str, Any] | None = None) -> bool:
    with transaction.atomic():
        req = _locked(request_id)
        if req is None:
            return False
        if req.status in ("pending", "sent", "failed"):
            req.status = "delivered"
            req.delivered_at = timezone.now()
            req.channel_used = channel
            req.save(update_fields=["status", "delivered_at", "channel_used"])
        elif req.delivered_at is None and req.status == "verified":
            req.delivered_at = timezone.now()
            req.save(update_fields=["delivered_at"])
        log_event(req.id, "delivered", channel=channel, detail=detail)
        return True


def mark_delivery_failed(
    request_id: str, channel: str, reason: str, *, provider_ref: str | None = None, final: bool = False
) -> None:
    with transaction.atomic():
        req = _locked(request_id)
        if req is None:
            return
        if final and req.status == "pending":
            req.status = "failed"
            req.save(update_fields=["status"])
        log_event(req.id, "failed", channel=channel, provider_ref=provider_ref, detail={"reason": reason})


def mark_all_channels_failed(request_id: str) -> None:
    with transaction.atomic():
        req = _locked(request_id)
        if req is not None and req.status in ("pending", "sent"):
            req.status = "failed"
            req.save(update_fields=["status"])


def mark_expired(request_id: str, *, reason: str = "ttl") -> bool:
    with transaction.atomic():
        req = _locked(request_id)
        if req is None or req.status not in ACTIVE_STATUSES:
            return False
        req.status = "expired"
        req.save(update_fields=["status"])
        log_event(req.id, "expired", channel=req.channel_used, detail={"reason": reason})
        return True


def sweep_expired(*, batch_size: int = 500, max_batches: int = 20) -> int:
    """Mark requests whose code ran out unused as expired (Celery Beat runs this every minute)."""
    total = 0
    for _ in range(max_batches):
        # A short grace period: the Redis key can outlive expires_at by a few milliseconds.
        cutoff = timezone.now() - timedelta(seconds=2)
        with transaction.atomic():
            rows = list(
                OtpRequest.objects.select_for_update(skip_locked=True)
                .filter(status__in=ACTIVE_STATUSES, expires_at__lte=cutoff)
                .order_by("expires_at")[:batch_size]
            )
            if not rows:
                break
            for req in rows:
                req.status = "expired"
            OtpRequest.objects.bulk_update(rows, ["status"])
            OtpEvent.objects.bulk_create(
                [new_event(req.id, "expired", channel=req.channel_used, detail={"reason": "ttl"}) for req in rows]
            )
        total += len(rows)
        if len(rows) < batch_size:
            break
    if total:
        log.info("marked %d unused codes as expired", total)
    return total


def find_by_provider_ref(provider_ref: str) -> tuple[str, str | None] | None:
    """Map a provider message id (from a webhook) back to (request_id, channel)."""
    if not provider_ref:
        return None
    row = (
        OtpEvent.objects.filter(provider_ref=provider_ref[:255], event="sent")
        .order_by("-id")
        .values_list("request_id", "channel")
        .first()
    )
    return (str(row[0]), row[1]) if row else None
