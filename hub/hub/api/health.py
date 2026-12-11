"""Liveness and readiness, for Render's health check and uptime monitors."""

from __future__ import annotations

from django.db import connection
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from .. import __version__
from ..channels import get_channels
from ..redisconn import get_redis
from .common import doc

TAG = "Health"


@doc(TAG, summary="Liveness", auth=[])
@api_view(["GET", "HEAD"])
def healthz(request: Request) -> Response:
    return Response({"status": "ok", "version": __version__})


@doc(TAG, summary="Readiness: Supabase (PostgreSQL) and Redis reachable", auth=[])
@api_view(["GET", "HEAD"])
def readyz(request: Request) -> Response:
    checks: dict[str, str] = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"error: {type(exc).__name__}"
    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"
    ready = all(v == "ok" for v in checks.values())
    body = {"status": "ready" if ready else "not_ready", "checks": checks, "channels": sorted(get_channels().adapters)}
    return Response(body, status=200 if ready else 503)
