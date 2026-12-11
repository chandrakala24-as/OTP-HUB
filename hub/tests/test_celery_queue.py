"""The production delivery path, through Celery: what the API puts on the queue (ids only, JSON),
the worker running it, the 20-second push fallback as a countdown, and the periodic jobs."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hub import tasks
from hub.queue import CeleryTaskQueue, set_queue
from otphub.celery import app as celery_app

from .conftest import Hub


class Broker:
    """Stands in for Redis between the API and the worker: keeps what was sent, as JSON."""

    def __init__(self) -> None:
        self.sent: list[tuple[list[Any], float | None]] = []

    def apply_async(self, args: tuple[Any, ...], countdown: float | None = None, **_: Any) -> None:
        self.sent.append((json.loads(json.dumps(list(args))), countdown))

    def work(self) -> int:
        """One pass of the worker: run the jobs queued so far, in order. Jobs those jobs queue
        (such as the push fallback, due 20 s later) wait for the next pass."""
        due, self.sent = self.sent, []
        for args, _ in due:
            tasks.run_job.apply(args=args).get()  # runs the real task body in this process
        return len(due)


@pytest.fixture
def broker(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> Broker:
    fake = Broker()
    monkeypatch.setattr(tasks.run_job, "apply_async", fake.apply_async)
    set_queue(CeleryTaskQueue())
    return fake


def test_send_is_delivered_by_the_worker_and_jobs_carry_only_ids(hub: Hub, broker: Broker) -> None:
    _, key = hub.create_app()
    sent = hub.send(key).json()
    assert sent["channel_used"] == "email" and not hub.email.sent  # the API only queued it

    [(args, countdown)] = broker.sent
    assert args == ["deliver", {"request_id": sent["request_id"], "step": 0}] and countdown is None

    assert broker.work() == 1
    code = hub.email.last_code()
    assert hub.email.sent[-1].request_id == sent["request_id"]
    assert hub.verify(key, request_id=sent["request_id"], code=code).json()["valid"] is True


def test_unacknowledged_push_falls_back_after_the_20_second_countdown(hub: Hub, broker: Broker) -> None:
    _, key = hub.create_app()
    device = hub.device()
    assert device.register(hub.enroll(key)).status_code == 201
    sent = hub.send(key).json()
    assert sent["channel_used"] == "push"

    broker.work()  # deliver: push (no code in it) + schedule the fallback
    assert hub.push.sent[-1].code is None and not hub.email.sent
    [(args, countdown)] = broker.sent
    assert args[0] == "push_timeout" and args[1]["request_id"] == sent["request_id"] and countdown == 20

    broker.work()  # 20 s later: the phone never confirmed, so email the same code
    pushed = device.open(device.pending().json()["codes"][0]["sealed"])["code"]
    assert hub.email.last_code() == pushed
    assert hub.verify(key, request_id=sent["request_id"], code=pushed).json()["valid"] is True


def test_job_arguments_never_hold_a_code(hub: Hub, broker: Broker) -> None:
    _, key = hub.create_app()
    hub.send(key)
    queued = json.dumps(broker.sent)
    broker.work()
    assert hub.email.last_code() not in queued


def test_worker_configuration() -> None:
    conf = celery_app.conf
    assert conf.task_serializer == "json" and conf.accept_content == ["json"]
    assert conf.task_default_queue == "otp-delivery"
    assert conf.task_ignore_result is True
    schedule = {entry["task"] for entry in conf.beat_schedule.values()}
    assert schedule == {"hub.check_alerts", "hub.sweep_expired"}
    registered = set(celery_app.tasks.keys())
    assert {"hub.run_job", "hub.check_alerts", "hub.sweep_expired"} <= registered


def test_redis_connections_stay_within_a_small_budget() -> None:
    # Redis Cloud's free plan allows 30 connections for all processes together, and a pool never
    # shrinks once grown: each process must stay small, and busy threads must wait, not open more.
    import redis
    from django.conf import settings

    from hub import redisconn

    saved = redisconn._client
    redisconn.set_redis(None)
    try:
        pool = redisconn.get_redis().connection_pool  # built lazily: nothing connects here
        assert isinstance(pool, redis.BlockingConnectionPool)
        assert pool.max_connections == settings.REDIS_MAX_CONNECTIONS <= 4
    finally:
        redisconn.set_redis(saved)
    assert celery_app.conf.broker_pool_limit == settings.CELERY_BROKER_POOL_LIMIT <= 2


def test_periodic_tasks_run(hub: Hub) -> None:
    assert tasks.sweep_expired.apply().get() == 0
    assert tasks.check_alerts.apply().get() == 0
