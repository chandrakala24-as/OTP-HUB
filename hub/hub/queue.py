"""Delivery queue. Slow providers run in Celery workers so they never block the API.

Job arguments are only ids (request_id, step); codes stay sealed in Redis, never in job data.
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from typing import Any

log = logging.getLogger(__name__)


class TaskQueue(ABC):
    @abstractmethod
    def enqueue(self, job: str, *, delay: float = 0, **kwargs: Any) -> None: ...


class CeleryTaskQueue(TaskQueue):
    """Sends jobs to the Celery worker through Redis (the `otp-delivery` queue)."""

    def enqueue(self, job: str, *, delay: float = 0, **kwargs: Any) -> None:
        from .tasks import run_job

        run_job.apply_async(args=(job, kwargs), countdown=delay if delay > 0 else None)


class InlineTaskQueue(TaskQueue):
    """Runs jobs in-process. For development and tests (QUEUE_MODE=inline).

    With `run_delayed=False`, delayed jobs are held in `scheduled` until `run_scheduled()`,
    which lets tests drive the 20-second push fallback deterministically.
    """

    def __init__(self, *, run_delayed: bool = True) -> None:
        self.run_delayed = run_delayed
        self.scheduled: list[tuple[float, str, dict[str, Any]]] = []

    @staticmethod
    def _run(job: str, kwargs: dict[str, Any]) -> None:
        from .jobs import run_job

        try:
            run_job(job, kwargs)
        except Exception:  # noqa: BLE001 - a failing job must not fail the API call
            log.exception("inline job %s failed", job)

    def enqueue(self, job: str, *, delay: float = 0, **kwargs: Any) -> None:
        if delay <= 0:
            self._run(job, kwargs)
            return
        if not self.run_delayed:
            self.scheduled.append((delay, job, kwargs))
            return

        def _later() -> None:
            from django.db import close_old_connections

            try:
                self._run(job, kwargs)
            finally:
                close_old_connections()

        timer = threading.Timer(delay, _later)
        timer.daemon = True
        timer.start()

    def run_scheduled(self) -> int:
        ran = 0
        while self.scheduled:
            _, job, kwargs = self.scheduled.pop(0)
            self._run(job, kwargs)
            ran += 1
        return ran


_queue: TaskQueue | None = None
_lock = threading.Lock()


def get_queue() -> TaskQueue:
    global _queue
    if _queue is None:
        with _lock:
            if _queue is None:
                from django.conf import settings

                _queue = InlineTaskQueue() if settings.QUEUE_MODE == "inline" else CeleryTaskQueue()
    return _queue


def set_queue(queue: TaskQueue | None) -> None:
    """Swap the queue (tests use an InlineTaskQueue that holds delayed jobs)."""
    global _queue
    _queue = queue
