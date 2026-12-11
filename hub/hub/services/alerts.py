"""Alerts on unusual spikes in sends, failures or lockouts (globally and per app)."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import timedelta
from typing import Any

import httpx
from django.conf import settings
from django.db.models import Count, QuerySet
from django.utils import timezone

from ..channels import get_channels
from ..models import Alert, ClientApp, OtpEvent, OtpRequest

log = logging.getLogger(__name__)
GLOBAL = "global"


def _counts_by_app(rows: QuerySet, app_field: str) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for row in rows.values(app_field).annotate(n=Count("id")).order_by():
        out[str(row[app_field])] += int(row["n"])
        out[GLOBAL] += int(row["n"])
    return out


def check_alerts() -> list[Alert]:
    s = settings
    now = timezone.now()
    window = timedelta(minutes=s.ALERT_WINDOW_MINUTES)
    baseline_start = now - timedelta(hours=s.ALERT_BASELINE_HOURS)
    windows_in_baseline = max((s.ALERT_BASELINE_HOURS * 60 - s.ALERT_WINDOW_MINUTES) / s.ALERT_WINDOW_MINUTES, 1)

    recent = _counts_by_app(OtpRequest.objects.filter(created_at__gte=now - window), "app_id")
    baseline = _counts_by_app(
        OtpRequest.objects.filter(created_at__gte=baseline_start, created_at__lt=now - window), "app_id"
    )

    def events(kinds: tuple[str, ...]) -> dict[str, int]:
        return _counts_by_app(
            OtpEvent.objects.filter(created_at__gte=now - window, event__in=kinds), "request__app_id"
        )

    failures = events(("failed",))
    outcomes = events(("sent", "verified", "failed"))
    lockouts = events(("locked",))
    names = {str(a.id): a.name for a in ClientApp.objects.only("id", "name")}

    candidates: list[tuple[str, str, str, dict[str, Any]]] = []
    for scope, n in recent.items():
        avg = baseline.get(scope, 0) / windows_in_baseline
        if n >= s.ALERT_MIN_SENDS and n > s.ALERT_SPIKE_FACTOR * max(avg, 1.0):
            candidates.append((
                "send_spike", scope,
                f"{n} codes requested in the last {s.ALERT_WINDOW_MINUTES} min (usual: {avg:.1f})",
                {"count": n, "baseline_avg": round(avg, 2)},
            ))
    for scope, n in failures.items():
        total = outcomes.get(scope, 0)
        rate = n / total if total else 0.0
        if n >= s.ALERT_MIN_FAILURES and rate >= s.ALERT_FAILURE_RATE:
            candidates.append((
                "failure_spike", scope,
                f"{n} failures in the last {s.ALERT_WINDOW_MINUTES} min ({rate:.0%} of outcomes)",
                {"failures": n, "outcomes": total, "rate": round(rate, 4)},
            ))
    for scope, n in lockouts.items():
        if n >= s.ALERT_LOCKOUT_THRESHOLD:
            candidates.append((
                "lockout_spike", scope,
                f"{n} users locked out in the last {s.ALERT_WINDOW_MINUTES} min",
                {"lockouts": n},
            ))

    created: list[Alert] = []
    cooldown_start = now - timedelta(minutes=s.ALERT_COOLDOWN_MINUTES)
    for kind, scope, message, data in candidates:
        app_id = None if scope == GLOBAL else scope
        recent_same = Alert.objects.filter(kind=kind, created_at__gte=cooldown_start)
        recent_same = recent_same.filter(app__isnull=True) if app_id is None else recent_same.filter(app_id=app_id)
        if recent_same.exists():
            continue
        who = "All apps" if app_id is None else names.get(scope, scope)
        created.append(Alert.objects.create(kind=kind, app_id=app_id, message=f"{who}: {message}", data=data))

    for alert in created:
        notify(alert)
    return created


def notify(alert: Alert) -> None:
    subject = f"[MT OTP Hub] {alert.kind.replace('_', ' ')}"
    email = get_channels().email
    for to in settings.ALERT_EMAILS:
        if email is None:
            break
        try:
            email.send_notice(to, subject, alert.message + "\n\nOpen the admin dashboard for details.")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - alerts must never crash the worker
            log.exception("could not email alert")
    if settings.ALERT_WEBHOOK_URL:
        try:
            with httpx.Client(timeout=10) as client:
                client.post(
                    settings.ALERT_WEBHOOK_URL,
                    json={"text": f"{subject}: {alert.message}", "kind": alert.kind, "data": alert.data},
                )
        except httpx.HTTPError:
            log.exception("could not post alert webhook")
