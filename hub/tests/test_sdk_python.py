"""The Python SDK (sdks/python) against the real hub API, end to end."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdks" / "python" / "src"))

from mt_otp_hub import (  # noqa: E402
    AuthenticationError,
    InvalidRequestError,
    NotFoundError,
    OtpHub,
    RateLimitedError,
)

from .conftest import Hub  # noqa: E402


def _sdk(hub: Hub, key: str) -> OtpHub:
    return OtpHub("http://hub.test", key, transport=httpx.WSGITransport(app=hub.wsgi))


def test_send_verify_status_and_enroll_through_the_sdk(hub: Hub) -> None:
    _, key = hub.create_app()
    with _sdk(hub, key) as sdk:
        sent = sdk.send("emp-1042", "Priya@Example.com", "login", client_ip="203.0.113.7")
        assert sent.channel_used == "email" and sent.expires_in == 300 and sent.resend_after == 60
        code = hub.email.last_code()

        wrong = "000000" if code != "000000" else "111111"
        miss = sdk.verify(wrong, request_id=sent.request_id)
        assert not miss and miss.reason == "invalid" and miss.attempts_left == 4

        ok = sdk.verify(code, request_id=sent.request_id)
        assert ok and ok.reason == "verified"
        assert not sdk.verify(code, request_id=sent.request_id)  # single use

        status = sdk.status(sent.request_id)
        assert status.status == "verified" and status.verified_at is not None
        assert [e.event for e in status.events][:2] == ["requested", "sent"]

        enrollment = sdk.enroll_device("emp-1042")
        assert enrollment.enrollment_uri.startswith("mtauth://enroll?") and enrollment.expires_in > 0


def test_sdk_raises_typed_errors(hub: Hub) -> None:
    _, key = hub.create_app()
    with _sdk(hub, key) as sdk:
        sdk.send("emp-1", "a@example.com", "login")
        with pytest.raises(RateLimitedError) as cooldown:
            sdk.send("emp-1", "a@example.com", "login")
        assert cooldown.value.code == "resend_cooldown" and 0 < (cooldown.value.retry_after or 0) <= 60

        with pytest.raises(InvalidRequestError) as no_device:
            sdk.send("emp-2", "b@example.com", "login", channel="push")
        assert no_device.value.code == "no_device"

        with pytest.raises(InvalidRequestError) as bad:
            sdk.send("emp-3", "not-an-address", "login")
        assert bad.value.status == 422

        with pytest.raises(NotFoundError):
            sdk.status("00000000-0000-0000-0000-000000000000")

    with _sdk(hub, "mtk_00000000_wrong") as stranger:
        with pytest.raises(AuthenticationError) as denied:
            stranger.send("emp-1", "a@example.com", "login")
        assert denied.value.code == "invalid_api_key"


def test_app_inbox_through_the_sdk(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=["email", "app"], allowed_purposes=["login", "gate_pass"])
    with _sdk(hub, key) as sdk:
        sent = sdk.send_to_app("parent-77", "gate_pass", message="Gate pass for Ravi, out 12 Dec 5 PM")
        assert sent.channel_used == "app" and sent.expires_in == 600

        inbox = sdk.inbox("parent-77")
        assert len(inbox) == 1 and inbox.server_time > 0
        [item] = list(inbox)
        assert item.request_id == sent.request_id and item.message == "Gate pass for Ravi, out 12 Dec 5 PM"
        assert item.purpose_label == "gate pass approval"
        assert item.code not in repr(item)  # never logged by accident
        assert len(sdk.inbox("parent-77", purpose="login")) == 0

        assert sdk.verify(item.code, request_id=sent.request_id)
        assert len(sdk.inbox("parent-77")) == 0
