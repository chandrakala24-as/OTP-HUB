"""Request shapes and error handling, against a mocked transport (no hub needed).
The end-to-end tests against the real API live in hub/tests/test_sdk_python.py."""

from __future__ import annotations

import json

import httpx
import pytest

from mt_otp_hub import (
    AsyncOtpHub,
    OtpHub,
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
)

KEY = "mtk_1a2b3c4d_secret-part-of-the-key"


def _hub(handler) -> OtpHub:  # type: ignore[no-untyped-def]
    return OtpHub("https://otp.example.com/", KEY, transport=httpx.MockTransport(handler))


def test_send_and_verify_requests() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/otp/send":
            return httpx.Response(200, json={"request_id": "r-1", "channel_used": "push", "expires_in": 300, "resend_after": 60})
        return httpx.Response(200, json={"valid": True, "reason": "verified", "request_id": "r-1"})

    with _hub(handler) as hub:
        sent = hub.send("emp-1", "+91 98765 43210", "login", client_ip="203.0.113.7")
        result = hub.verify(" 123456 ", request_id=sent.request_id)
    assert sent.request_id == "r-1" and sent.channel_used == "push"
    assert result and result.reason == "verified"

    send, verify = seen
    assert str(send.url) == "https://otp.example.com/v1/otp/send"
    assert send.headers["X-API-Key"] == KEY and send.headers["User-Agent"].startswith("mt-otp-hub-python/")
    assert json.loads(send.content) == {"user_ref": "emp-1", "destination": "+91 98765 43210", "purpose": "login", "client_ip": "203.0.113.7"}
    assert json.loads(verify.content) == {"code": "123456", "method": "otp", "request_id": "r-1"}


def test_totp_and_user_ref_verification_bodies() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"valid": False, "reason": "invalid", "attempts_left": 2})

    with _hub(handler) as hub:
        assert not hub.verify_totp("emp-1", "login", "654321")
        result = hub.verify("123456", user_ref="emp-1", purpose="payment")
    assert result.attempts_left == 2
    assert bodies == [
        {"code": "654321", "method": "totp", "user_ref": "emp-1", "purpose": "login"},
        {"code": "123456", "method": "otp", "user_ref": "emp-1", "purpose": "payment"},
    ]
    with pytest.raises(ValueError):
        OtpHub("https://otp.example.com", KEY).verify("123456")  # no target


def test_errors_are_typed_and_carry_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("send"):
            return httpx.Response(429, headers={"Retry-After": "42"},
                                  json={"error": {"code": "resend_cooldown", "message": "Wait before sending another code"}})
        return httpx.Response(403, json={"error": {"code": "app_suspended", "message": "This app is suspended"}})

    with _hub(handler) as hub:
        with pytest.raises(RateLimitedError) as limited:
            hub.send("emp-1", "a@example.com", "login")
        with pytest.raises(PermissionDeniedError) as denied:
            hub.status("r-1")
    assert limited.value.code == "resend_cooldown" and limited.value.retry_after == 42 and limited.value.status == 429
    assert denied.value.code == "app_suspended"


def test_unreachable_hub_and_server_errors() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with _hub(down) as hub, pytest.raises(ServiceUnavailableError):
        hub.send("emp-1", "a@example.com", "login")
    with _hub(lambda r: httpx.Response(502, text="Bad gateway")) as hub, pytest.raises(ServiceUnavailableError) as bad:
        hub.status("r-1")
    assert bad.value.status == 502


def test_key_is_never_shown_and_settings_come_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = OtpHub("https://otp.example.com", KEY)
    assert "secret-part" not in repr(hub)
    monkeypatch.setenv("MT_OTP_HUB_URL", "https://env.example.com")
    monkeypatch.setenv("MT_OTP_HUB_API_KEY", KEY)
    assert OtpHub().base_url == "https://env.example.com"
    monkeypatch.delenv("MT_OTP_HUB_API_KEY")
    with pytest.raises(ValueError):
        OtpHub()


async def test_async_client() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"enrollment_token": "t", "enrollment_uri": "mtauth://enroll?t=t", "expires_in": 600})

    async with AsyncOtpHub("https://otp.example.com", KEY, transport=httpx.MockTransport(handler)) as hub:
        enrollment = await hub.enroll_device("emp-1")
    assert enrollment.enrollment_uri == "mtauth://enroll?t=t" and enrollment.expires_in == 600
