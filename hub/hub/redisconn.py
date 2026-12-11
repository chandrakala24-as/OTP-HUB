"""The hub's Redis client (Redis 7.4): live codes, counters, lockouts, inboxes and device queues."""

from __future__ import annotations

import redis

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    """One pooled client per process, built on first use from REDIS_URL."""
    global _client
    if _client is None:
        from django.conf import settings

        _client = redis.Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            max_connections=settings.REDIS_MAX_CONNECTIONS,
            socket_timeout=5,
            socket_connect_timeout=5,
            health_check_interval=30,
        )
    return _client


def set_redis(client: redis.Redis | None) -> None:
    """Swap the client (tests use fakeredis); None makes the next call build a fresh one."""
    global _client
    _client = client
