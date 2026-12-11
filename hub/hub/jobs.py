"""Queue job entry points: the Celery task `hub.run_job` and the inline queue both call `run_job`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .services import delivery

JOBS: dict[str, Callable[..., None]] = {
    "deliver": delivery.deliver,
    "push_timeout": delivery.push_timeout,
    "provider_failed": delivery.provider_failed,
}


def run_job(name: str, kwargs: dict[str, Any]) -> None:
    JOBS[name](**kwargs)
