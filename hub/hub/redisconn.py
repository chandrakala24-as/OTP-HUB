"""The hub's Redis client (Redis 7.4): live codes, counters, lockouts, inboxes and device queues."""

from __future__ import annotations

import redis

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    """One pooled client per process, built on first use from REDIS_URL.

    The pool holds at most REDIS_MAX_CONNECTIONS connections. A thread that finds them all busy waits
    up to REDIS_POOL_TIMEOUT_SECONDS for one instead of opening another: Redis Cloud's free plan
    allows only 30 connections for every process together (web, worker, and any local copy).
    """
    global _client
    if _client is None:
        from django.conf import settings

        pool = redis.BlockingConnectionPool.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            max_connections=settings.REDIS_MAX_CONNECTIONS,
            timeout=settings.REDIS_POOL_TIMEOUT_SECONDS,
            socket_timeout=5,
            socket_connect_timeout=5,
            health_check_interval=30,
        )
        _client = redis.Redis(connection_pool=pool)
    return _client


def set_redis(client: redis.Redis | None) -> None:
    """Swap the client (tests use fakeredis); None makes the next call build a fresh one."""
    global _client
    _client = client
