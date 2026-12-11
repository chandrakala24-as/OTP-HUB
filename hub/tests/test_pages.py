"""Health checks, the API reference, the dashboard files and the security headers around them."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from django.core.wsgi import get_wsgi_application
from pytest_django import Settings as SettingsWrapper

from hub import __version__
from hub.middleware import DASHBOARD_CSP, DOCS_CSP

from .conftest import Hub, wsgi_client


def test_health_and_readiness(hub: Hub) -> None:
    live = hub.client.get("/healthz")
    assert live.json() == {"status": "ok", "version": __version__}
    ready = hub.client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"database": "ok", "redis": "ok"}
    assert "content-security-policy" not in ready.headers


def test_readiness_fails_when_redis_is_down(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    def down() -> None:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(hub.redis, "ping", down)
    ready = hub.client.get("/readyz")
    assert ready.status_code == 503 and ready.json()["checks"]["redis"].startswith("error")


def test_api_reference(hub: Hub) -> None:
    schema = hub.client.get("/openapi.json")
    assert schema.status_code == 200
    spec = schema.json()
    assert spec["info"]["title"] == "MT OTP Hub"
    for path in ("/v1/otp/send", "/v1/otp/verify", "/v1/devices/register", "/admin/auth/login"):
        assert path in spec["paths"], path
    assert "ApiKeyAuth" in spec["components"]["securitySchemes"]
    docs = hub.client.get("/docs")
    assert docs.status_code == 200 and "swagger" in docs.text.lower()
    assert docs.headers["content-security-policy"] == DOCS_CSP


def test_unknown_api_paths_answer_in_json(hub: Hub) -> None:
    for path in ("/v1/nothing-here", "/admin/nothing-here"):
        resp = hub.client.get(path)
        assert resp.status_code == 404 and resp.json()["error"]["code"] == "not_found"
        assert resp.headers["cache-control"] == "no-store"
    wrong_method = hub.client.get("/v1/otp/send")
    assert wrong_method.status_code == 405 and wrong_method.json()["error"]["code"] == "method_not_allowed"


@pytest.fixture
def dashboard(tmp_path: Path, settings: SettingsWrapper) -> Iterator[httpx.Client]:
    """A built dashboard (index.html + a Vite-hashed asset), served by a fresh hub process."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>MT OTP Hub</title><div id=root></div>", encoding="utf-8")
    (tmp_path / "assets" / "index-3f9a1c2b.js").write_text("console.log('dashboard')", encoding="utf-8")
    settings.DASHBOARD_DIR = tmp_path
    settings.WHITENOISE_ROOT = str(tmp_path)
    with wsgi_client(get_wsgi_application()) as client:
        yield client


def test_dashboard_is_served_with_strict_headers(dashboard: httpx.Client) -> None:
    home = dashboard.get("/")
    assert home.status_code == 200 and "MT OTP Hub" in home.text
    assert home.headers["content-security-policy"] == DASHBOARD_CSP
    assert home.headers["cache-control"] == "no-cache" and home.headers["x-frame-options"] == "DENY"

    deep_link = dashboard.get("/apps/123")  # a page reload inside the dashboard
    assert deep_link.status_code == 200 and deep_link.text == home.text
    assert deep_link.headers["cache-control"] == "no-cache"

    asset = dashboard.get("/assets/index-3f9a1c2b.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    assert dashboard.post("/").status_code == 405


def test_missing_dashboard_build_is_explained(settings: SettingsWrapper, tmp_path: Path) -> None:
    settings.DASHBOARD_DIR = tmp_path / "not-built"
    settings.WHITENOISE_ROOT = None
    with wsgi_client(get_wsgi_application()) as client:
        resp = client.get("/")
    assert resp.status_code == 404 and "npm run build" in resp.json()["error"]["message"]
