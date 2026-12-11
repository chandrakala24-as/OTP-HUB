"""Dashboard numbers: traffic, success rates, channels, apps, push fallbacks."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any

from django.db.models import Case, CharField, Count, F, Q, QuerySet, Value, When
from django.db.models.functions import Trunc
from django.utils import timezone

from ..models import ACTIVE_STATUSES, OtpEvent, OtpRequest

STATUSES = ("pending", "sent", "delivered", "verified", "failed", "expired", "locked", "cancelled")


def _effective_status(now: datetime) -> Case:
    return Case(
        When(status__in=ACTIVE_STATUSES, expires_at__lte=now, then=Value("expired")),
        default=F("status"),
        output_field=CharField(),
    )


def _by_status(rows: QuerySet, now: datetime) -> dict[str, int]:
    grouped = rows.annotate(eff=_effective_status(now)).values("eff").annotate(n=Count("id")).order_by()
    return {row["eff"]: int(row["n"]) for row in grouped}


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def overview(*, hours: int, app_id: uuid.UUID | None = None, tz_offset_minutes: int = 0) -> dict[str, Any]:
    """tz_offset_minutes: the viewer's offset east of UTC (IST = 330), so hourly and daily buckets
    line up with their clock. A fixed offset: across a DST change, older buckets shift by an hour."""
    now = timezone.now()
    since = now - timedelta(hours=hours)
    requests = OtpRequest.objects.all()
    if app_id:
        requests = requests.filter(app_id=app_id)
    window = requests.filter(created_at__gte=since)
    verified = Count("id", filter=Q(status="verified"))

    by_status = _by_status(window, now)
    requested = sum(by_status.values())
    effective = requested - by_status.get("cancelled", 0)
    totals = {s: int(by_status.get(s, 0)) for s in STATUSES}

    by_channel = [
        {
            "channel": row["channel_used"] or "none",
            "requests": int(row["n"]),
            "verified": int(row["v"]),
            "success_rate": _rate(int(row["v"]), int(row["n"])),
        }
        for row in window.values("channel_used").annotate(n=Count("id"), v=verified).order_by()
    ]
    by_app = [
        {
            "app_id": str(row["app_id"]),
            "name": row["app__name"],
            "requests": int(row["n"]),
            "verified": int(row["v"]),
            "success_rate": _rate(int(row["v"]), int(row["n"])),
        }
        for row in window.values("app_id", "app__name").annotate(n=Count("id"), v=verified).order_by("-n")
    ]

    unit = "hour" if hours <= 72 else "day"
    step = timedelta(hours=1) if unit == "hour" else timedelta(days=1)
    shift = timedelta(minutes=tz_offset_minutes)
    viewer_tz = dt_timezone(shift)
    # The series starts at the local bucket boundary on or before `since`, so its first point is a
    # whole hour or day (a sliver of one would draw a false dip). Tiles above use the exact window.
    start = (since + shift).replace(minute=0, second=0, microsecond=0)  # local wall clock
    if unit == "day":
        start = start.replace(hour=0)
    series = (
        requests.filter(created_at__gte=start - shift)
        .annotate(bucket=Trunc("created_at", unit, tzinfo=viewer_tz))
        .values("bucket")
        .annotate(n=Count("id"), v=verified, f=Count("id", filter=Q(status__in=("failed", "locked"))))
        .order_by("bucket")
    )
    by_bucket: dict[str, tuple[int, int, int]] = {}
    for row in series:
        bucket = row["bucket"]
        if isinstance(bucket, datetime):
            if bucket.tzinfo is None:
                bucket = bucket.replace(tzinfo=viewer_tz)
            key = bucket.astimezone(viewer_tz).strftime("%Y-%m-%dT%H:00:00")
        else:
            key = str(bucket)[:19]
        n, v, f = by_bucket.get(key, (0, 0, 0))
        by_bucket[key] = (n + int(row["n"]), v + int(row["v"]), f + int(row["f"]))
    timeseries = []
    cursor = start
    while cursor <= now + shift:
        key = cursor.strftime("%Y-%m-%dT%H:00:00")
        n, v, f = by_bucket.get(key, (0, 0, 0))
        # Report each bucket as the UTC instant its local start corresponds to.
        timeseries.append({
            "bucket": (cursor - shift).isoformat(), "requested": n, "verified": v, "failed": f,
            "partial": cursor + step > now + shift,  # the bucket still in progress
        })
        cursor += step

    # Push: how often the MT Authenticator answered, and how often we fell back.
    events = OtpEvent.objects.filter(created_at__gte=since)
    if app_id:
        events = events.filter(request__app_id=app_id)

    def distinct_requests(rows: QuerySet) -> int:
        return rows.values("request_id").distinct().count()

    push_planned = distinct_requests(events.filter(event="requested", channel="push"))
    push_acked = distinct_requests(events.filter(event="delivered", channel="push"))
    planned_push = OtpEvent.objects.filter(event="requested", channel="push").values("request_id")
    fell_back = distinct_requests(
        events.filter(event="sent", channel__isnull=False, request_id__in=planned_push).exclude(channel="push")
    )
    failed_events = events.filter(event="failed").count()

    # The window before this one, for deltas on the dashboard tiles.
    prev = _by_status(requests.filter(created_at__gte=since - timedelta(hours=hours), created_at__lt=since), now)
    prev_requested = sum(prev.values())
    prev_effective = prev_requested - prev.get("cancelled", 0)
    previous = {
        "requested": prev_requested,
        "verified": int(prev.get("verified", 0)),
        "failed": int(prev.get("failed", 0)),
        "success": _rate(int(prev.get("verified", 0)), prev_effective),
        "delivery_failure": _rate(int(prev.get("failed", 0)), prev_effective),
    }

    return {
        "window_hours": hours,
        "generated_at": now.isoformat(),
        "previous": previous,
        "totals": {"requested": requested, **totals},
        "rates": {
            "success": _rate(totals["verified"], effective),
            "delivery_failure": _rate(totals["failed"], effective),
            "expired": _rate(totals["expired"], effective),
            "push_ack": _rate(push_acked, push_planned),
        },
        "push": {"planned": push_planned, "acknowledged": push_acked, "fell_back": fell_back},
        "failed_events": failed_events,
        "by_channel": by_channel,
        "by_app": by_app,
        "timeseries": timeseries,
        "bucket": unit,
    }
