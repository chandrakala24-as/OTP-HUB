"""Celery tasks. Start the worker (with the periodic jobs) from the hub folder:

    celery -A otphub worker --beat --pool threads --concurrency 4 --loglevel INFO

    hub.run_job        delivery jobs: send a code, the 20-second push fallback, provider failures
    hub.check_alerts   spike alerts (sends, failures, lockouts), every ALERT_CHECK_INTERVAL_SECONDS
    hub.sweep_expired  marks unused codes as expired in the logs, every minute
"""

from __future__ import annotations

import logging
from typing import Any

from celery import shared_task

log = logging.getLogger(__name__)


@shared_task(name="hub.run_job", ignore_result=True)
def run_job(name: str, kwargs: dict[str, Any]) -> None:
    from .jobs import run_job as run

    run(name, kwargs)


@shared_task(name="hub.check_alerts", ignore_result=True)
def check_alerts() -> int:
    from .services.alerts import check_alerts as check

    created = check()
    for alert in created:
        log.warning("ALERT %s: %s", alert.kind, alert.message)
    return len(created)


@shared_task(name="hub.sweep_expired", ignore_result=True)
def sweep_expired() -> int:
    from .services.tracker import sweep_expired as sweep

    return sweep()
