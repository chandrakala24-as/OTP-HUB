"""Send / verify / status through the public API, with email as the channel (no device)."""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest
from django.utils import timezone
from pytest_django import Settings as SettingsWrapper

from hub.channels import DeliveryError
from hub.models import AppUser, ClientApp, OtpEvent, OtpRequest
from hub.services import tracker

from .conftest import Hub


def _wrong(code: str) -> str:
    return "000000" if code != "000000" else "111111"


def test_send_and_verify_by_request_id(hub: Hub) -> None:
    _, key = hub.create_app()
    resp = hub.send(key)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["channel_used"] == "email"  # no MT Authenticator device -> email
    assert body["expires_in"] == 300 and body["resend_after"] == 60
    code = hub.email.last_code()
    assert hub.email.sent[-1].to == "user@example.com"

    ok = hub.verify(key, request_id=body["request_id"], code=code)
    assert ok.json() == {"valid": True, "reason": "verified", "request_id": body["request_id"]}

    again = hub.verify(key, request_id=body["request_id"], code=code)
    assert again.json()["valid"] is False and again.json()["reason"] == "invalid"  # single use

    status = hub.status(key, body["request_id"])
    assert status["status"] == "verified" and status["verified_at"]
    assert [e["event"] for e in status["events"]] == ["requested", "sent", "verified"]


def test_verify_by_user_ref_and_purpose(hub: Hub) -> None:
    _, key = hub.create_app()
    hub.send(key, user_ref="emp-42", destination="emp42@example.com")
    resp = hub.verify(key, user_ref="emp-42", purpose="login", code=hub.email.last_code())
    assert resp.json()["valid"] is True


def test_code_for_one_purpose_is_never_accepted_for_another(hub: Hub) -> None:
    _, key = hub.create_app()
    sent = hub.send(key, purpose="login").json()
    code = hub.email.last_code()
    assert hub.verify(key, user_ref="u-1", purpose="payment", code=code).json()["valid"] is False
    assert hub.verify(key, request_id=sent["request_id"], purpose="payment", code=code).json()["valid"] is False
    assert hub.verify(key, user_ref="u-1", purpose="login", code=code).json()["valid"] is True


def test_new_code_cancels_the_old_one(hub: Hub) -> None:
    app_id, key = hub.create_app()
    first = hub.send(key).json()
    old_code = hub.email.last_code()
    hub.clear_cooldown(app_id)
    second = hub.send(key).json()
    new_code = hub.email.last_code()

    assert hub.verify(key, request_id=first["request_id"], code=old_code).json()["valid"] is False
    if old_code != new_code:
        assert hub.verify(key, user_ref="u-1", purpose="login", code=old_code).json()["valid"] is False
    assert hub.verify(key, request_id=second["request_id"], code=new_code).json()["valid"] is True
    assert OtpRequest.objects.get(pk=first["request_id"]).status == "cancelled"


def test_resend_cooldown(hub: Hub) -> None:
    _, key = hub.create_app()
    assert hub.send(key).status_code == 200
    resp = hub.send(key)
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "resend_cooldown"
    assert 0 < int(resp.headers["Retry-After"]) <= 60


def test_max_sends_per_hour_per_user_and_purpose(hub: Hub) -> None:
    app_id, key = hub.create_app()
    for _ in range(3):  # payment: 3 per hour
        assert hub.send(key, purpose="payment").status_code == 200
        hub.clear_cooldown(app_id, "payment")
    resp = hub.send(key, purpose="payment")
    assert resp.status_code == 429 and resp.json()["error"]["scope"] == "user"
    # cooldown was released because nothing was sent
    hub.clear_cooldown(app_id, "payment")
    assert hub.send(key, purpose="login").status_code == 200


def test_lockout_after_too_many_wrong_attempts(hub: Hub) -> None:
    app_id, key = hub.create_app()
    sent = hub.send(key, purpose="password_reset").json()  # 3 attempts
    code = hub.email.last_code()
    wrong = _wrong(code)
    r1 = hub.verify(key, request_id=sent["request_id"], code=wrong).json()
    assert r1 == {"valid": False, "reason": "invalid", "attempts_left": 2}
    hub.verify(key, request_id=sent["request_id"], code=wrong)
    r3 = hub.verify(key, request_id=sent["request_id"], code=wrong).json()
    assert r3["reason"] == "locked" and r3["retry_after"] == 900

    # The code is deleted and the user + purpose is locked for 15 minutes.
    assert hub.verify(key, request_id=sent["request_id"], code=code).json()["reason"] == "locked"
    assert hub.verify(key, user_ref="u-1", purpose="password_reset", code=code).json()["reason"] == "locked"
    hub.clear_cooldown(app_id, "password_reset")
    blocked = hub.send(key, purpose="password_reset")
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "locked"
    # Other purposes are unaffected.
    assert hub.send(key, purpose="login").status_code == 200

    status = hub.status(key, sent["request_id"])
    assert status["status"] == "locked"
    assert [e["event"] for e in status["events"]].count("failed") == 3
    assert "locked" in [e["event"] for e in status["events"]]


def test_unknown_users_get_identical_answers(hub: Hub) -> None:
    _, key = hub.create_app()
    hub.send(key, user_ref="real-user")
    wrong = _wrong(hub.email.last_code())
    known = hub.verify(key, user_ref="real-user", purpose="login", code=wrong)
    unknown = hub.verify(key, user_ref="nobody", purpose="login", code=wrong)
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json() == {"valid": False, "reason": "invalid", "attempts_left": 4}
    for _ in range(4):
        last = hub.verify(key, user_ref="nobody", purpose="login", code=wrong)
    assert last.json()["reason"] == "locked"  # unknown users lock the same way


def test_expiry_via_ttl(hub: Hub) -> None:
    app_id, key = hub.create_app()
    sent = hub.send(key).json()
    code = hub.email.last_code()
    # Simulate Redis expiring every key of the code at its TTL.
    for name in list(hub.redis.scan_iter(match=f"otp:{app_id}:login:*")):
        if not name.endswith(":cooldown"):
            hub.redis.delete(name)
    hub.redis.delete(f"otpx:{sent['request_id']}")
    OtpRequest.objects.filter(pk=sent["request_id"]).update(expires_at=timezone.now() - timedelta(seconds=10))

    by_id = hub.verify(key, request_id=sent["request_id"], code=code).json()
    assert by_id["reason"] == "expired"
    by_user = hub.verify(key, user_ref="u-1", purpose="login", code=code).json()
    assert by_user["reason"] == "invalid"  # never reveals that a code existed
    assert hub.status(key, sent["request_id"])["status"] == "expired"

    # The minute sweep (Celery Beat) writes the "expired" event, once.
    assert tracker.sweep_expired() == 1
    assert tracker.sweep_expired() == 0
    events = list(OtpEvent.objects.filter(request_id=sent["request_id"]).order_by("id"))
    assert events[-1].event == "expired" and events[-1].detail == {"reason": "ttl"}
    assert OtpRequest.objects.get(pk=sent["request_id"]).status == "expired"


def test_sweep_leaves_live_codes_alone(hub: Hub) -> None:
    _, key = hub.create_app()
    sent = hub.send(key).json()
    assert tracker.sweep_expired() == 0
    assert hub.status(key, sent["request_id"])["status"] == "sent"
    assert hub.verify(key, request_id=sent["request_id"], code=hub.email.last_code()).json()["valid"] is True


def test_api_key_and_registry_checks(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=["email"], allowed_purposes=["login"])
    assert hub.client.post("/v1/otp/send", json={}).status_code == 401
    assert hub.send("mtk_00000000_bogus").status_code == 401
    assert hub.send(key, purpose="payment").json()["error"]["code"] == "purpose_not_allowed"
    assert hub.send(key, channel="sms", destination="+919876543210").json()["error"]["code"] == "channel_not_allowed"
    assert hub.send(key, destination="not a destination").status_code == 422
    # Phone destination but the app may only use email -> nothing can reach it.
    resp = hub.send(key, destination="+919876543210")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "no_channel_available"


def test_suspended_app_is_refused(hub: Hub) -> None:
    app_id, key = hub.create_app()
    ClientApp.objects.filter(pk=app_id).update(status="suspended")
    assert hub.send(key).status_code == 403


def test_status_is_scoped_to_the_calling_app(hub: Hub) -> None:
    _, key_a = hub.create_app()
    _, key_b = hub.create_app(name="GenPrep", slug="genprep")
    sent = hub.send(key_a).json()
    resp = hub.client.get(f"/v1/otp/status/{sent['request_id']}", headers={"X-API-Key": key_b})
    assert resp.status_code == 404
    assert hub.verify(key_b, request_id=sent["request_id"], code=hub.email.last_code()).json()["valid"] is False


def test_phone_destination_uses_sms_and_is_stored_encrypted(hub: Hub) -> None:
    _, key = hub.create_app()
    resp = hub.send(key, destination="98765 43210")  # default country code +91
    assert resp.json()["channel_used"] == "sms"
    assert hub.sms.sent[-1].to == "+919876543210"
    user = AppUser.objects.get()
    assert user.phone_enc and "9876543210" not in user.phone_enc
    assert user.phone_hash and "9876543210" not in user.phone_hash


def test_fallback_to_next_channel_when_delivery_fails(hub: Hub) -> None:
    _, key = hub.create_app()
    # Teach the hub the user's phone, then email fails -> SMS to the known phone.
    hub.send(key, destination="+919876543210", purpose="signup")
    hub.email.fail = DeliveryError("smtp down")
    resp = hub.send(key, destination="user@example.com")
    assert resp.json()["channel_used"] == "email"
    status = hub.status(key, resp.json()["request_id"])
    assert status["channel_used"] == "sms"
    assert hub.sms.sent[-1].request_id == resp.json()["request_id"]


def test_rate_limits_per_destination_ip_and_app(hub: Hub, settings: SettingsWrapper) -> None:
    settings.RL_DESTINATION_SENDS_PER_HOUR = 2
    _, key = hub.create_app()
    for i in range(2):
        assert hub.send(key, user_ref=f"u{i}", destination="same@example.com").status_code == 200
    r = hub.send(key, user_ref="u9", destination="same@example.com")
    assert r.status_code == 429 and r.json()["error"]["scope"] == "destination"

    settings.RL_IP_SENDS_PER_HOUR = 1
    assert hub.send(key, user_ref="a", destination="a@example.com", client_ip="203.0.113.7").status_code == 200
    r = hub.send(key, user_ref="b", destination="b@example.com", client_ip="203.0.113.7")
    assert r.status_code == 429 and r.json()["error"]["scope"] == "ip"

    _, key2 = hub.create_app(name="QB", slug="qb-portal", rate_limit_per_hour=1)
    assert hub.send(key2, user_ref="x", destination="x@example.com").status_code == 200
    r = hub.send(key2, user_ref="y", destination="y@example.com")
    assert r.status_code == 429 and r.json()["error"]["scope"] == "app"


def test_refused_send_does_not_use_up_other_limits(hub: Hub, settings: SettingsWrapper) -> None:
    """A send refused by one limit is rolled back from the others (one pipeline, all scopes)."""
    settings.RL_DESTINATION_SENDS_PER_HOUR = 1
    app_id, key = hub.create_app(rate_limit_per_hour=2)
    assert hub.send(key, user_ref="a", destination="same@example.com").status_code == 200
    refused = hub.send(key, user_ref="b", destination="same@example.com")
    assert refused.status_code == 429 and refused.json()["error"]["scope"] == "destination"
    # The refused send didn't count against the app's hourly budget of 2.
    assert hub.send(key, user_ref="c", destination="c@example.com").status_code == 200


def test_errors_never_echo_codes(hub: Hub) -> None:
    _, key = hub.create_app()
    resp = hub.verify(key, user_ref="u-1", purpose="login", code="9876543210987")
    assert resp.status_code == 422
    assert "9876543210987" not in resp.text


def test_validation_errors_name_the_field(hub: Hub) -> None:
    _, key = hub.create_app()
    resp = hub.client.post(
        "/v1/otp/send", json={"user_ref": "u-1", "purpose": "login", "destination": "a@b.com", "colour": "red"},
        headers={"X-API-Key": key},
    )
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "validation_error"
    assert {"field": "colour", "problem": "Extra inputs are not permitted"} in error["fields"]
    bad = hub.client.post("/v1/otp/send", content=b"{not json", headers={"X-API-Key": key, "Content-Type": "application/json"})
    assert bad.status_code in (400, 422) and "error" in bad.json()


def test_codes_and_keys_never_reach_logs_or_events(hub: Hub, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    _, key = hub.create_app()
    sent = hub.send(key).json()
    code = hub.email.last_code()
    hub.verify(key, request_id=sent["request_id"], code=_wrong(code))
    hub.verify(key, request_id=sent["request_id"], code=code)
    assert code not in caplog.text and key not in caplog.text
    for event in OtpEvent.objects.all():
        assert code not in str(event.detail) and code not in str(event.provider_ref)
    # Redis holds only the hash and an encrypted plan.
    for name in hub.redis.scan_iter():
        if hub.redis.type(name) == "string":
            assert code not in (hub.redis.get(name) or "")


def test_api_responses_are_never_cached(hub: Hub) -> None:
    _, key = hub.create_app()
    resp = hub.send(key)
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-content-type-options"] == "nosniff"
