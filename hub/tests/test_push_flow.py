"""MT Authenticator: enrollment, signed requests, push + fetch + ack, 20 s fallback, TOTP."""

from __future__ import annotations

import json
import time
from typing import Any

from pytest_django import Settings as SettingsWrapper

from hub.channels import DeliveryError
from hub.models import Device as DeviceRow
from hub.services.totp import hotp, totp

from .conftest import Device, Hub


def _linked(hub: Hub, **app_kwargs: Any) -> tuple[str, str, Device]:
    app_id, key = hub.create_app(**app_kwargs)
    device = hub.device()
    resp = device.register(hub.enroll(key))
    assert resp.status_code == 201, resp.text
    return app_id, key, device


def test_push_is_primary_and_code_is_fetched_sealed(hub: Hub) -> None:
    _, key, device = _linked(hub)
    sent = hub.send(key).json()
    assert sent["channel_used"] == "push"
    push = hub.push.sent[-1]
    assert push.code is None and push.device_id == device.device_id  # push carries no code
    assert not hub.email.sent

    pending = device.pending().json()["codes"]
    assert len(pending) == 1 and pending[0]["app_name"] == "ERP" and pending[0]["purpose_label"] == "login"
    opened = device.open(pending[0]["sealed"])
    assert opened["request_id"] == sent["request_id"] and len(opened["code"]) == 6

    assert device.ack(sent["request_id"]).status_code == 204
    status = hub.status(key, sent["request_id"])
    assert status["status"] == "delivered" and status["delivered_at"]

    assert hub.verify(key, request_id=sent["request_id"], code=opened["code"]).json()["valid"] is True
    assert device.pending().json()["codes"] == []  # gone once used

    # Acked in time -> the 20-second fallback does nothing.
    assert hub.queue.run_scheduled() == 1
    assert not hub.email.sent


def test_push_not_acknowledged_falls_back_to_email_with_same_code(hub: Hub) -> None:
    _, key, device = _linked(hub)
    sent = hub.send(key).json()
    assert hub.queue.scheduled[0][0] == 20  # PUSH_ACK_TIMEOUT_SECONDS
    hub.queue.run_scheduled()

    assert hub.email.sent and hub.email.sent[-1].request_id == sent["request_id"]
    pushed_code = device.open(device.pending().json()["codes"][0]["sealed"])["code"]
    assert hub.email.last_code() == pushed_code  # one code, whichever channel arrives first

    status = hub.status(key, sent["request_id"])
    assert status["channel_used"] == "email"
    reasons = [e["detail"].get("reason") for e in status["events"] if e["event"] == "failed"]
    assert "push_not_acknowledged" in reasons
    assert hub.verify(key, request_id=sent["request_id"], code=pushed_code).json()["valid"] is True


def test_push_failure_falls_back_immediately(hub: Hub) -> None:
    _, key, _ = _linked(hub)
    hub.push.fail = DeliveryError("fcm down")
    sent = hub.send(key).json()
    assert hub.email.sent and hub.email.sent[-1].request_id == sent["request_id"]
    assert not hub.queue.scheduled


def test_dead_push_token_is_forgotten(hub: Hub) -> None:
    _, key, device = _linked(hub)
    hub.push.fail = DeliveryError("token not registered", permanent=True, invalid_target=True)
    sent = hub.send(key).json()
    assert hub.email.sent[-1].request_id == sent["request_id"]
    assert DeviceRow.objects.get(pk=device.device_id).push_token is None


def test_send_another_way(hub: Hub) -> None:
    app_id, key, _ = _linked(hub)
    hub.send(key)
    hub.clear_cooldown(app_id)
    resp = hub.send(key, channel="email").json()
    assert resp["channel_used"] == "email" and hub.email.sent
    hub.clear_cooldown(app_id)
    mismatch = hub.send(key, channel="sms")
    assert mismatch.status_code == 422 and mismatch.json()["error"]["code"] == "destination_mismatch"


def test_explicit_push_without_device(hub: Hub) -> None:
    _, key = hub.create_app()
    resp = hub.send(key, channel="push")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "no_device"


def test_signed_requests_are_enforced(hub: Hub) -> None:
    _, _, device = _linked(hub)
    # Missing signature
    assert hub.client.get("/v1/devices/pending").status_code == 401
    # Tampered signature
    headers = device.headers("GET", "/v1/devices/pending", b"")
    headers["X-Signature"] = device.headers("GET", "/v1/devices/other", b"")["X-Signature"]
    assert hub.client.get("/v1/devices/pending", headers=headers).json()["error"]["code"] == "bad_signature"
    # Replay
    headers = device.headers("GET", "/v1/devices/pending", b"", nonce="fixed-nonce-1")
    assert hub.client.get("/v1/devices/pending", headers=headers).status_code == 200
    replay = hub.client.get("/v1/devices/pending", headers=headers)
    assert replay.json()["error"]["code"] == "replayed_request"
    # Stale timestamp
    stale = device.headers("GET", "/v1/devices/pending", b"", timestamp=int(time.time()) - 3600)
    assert hub.client.get("/v1/devices/pending", headers=stale).json()["error"]["code"] == "stale_request"
    # Another device's key can't impersonate
    impostor = hub.device()
    impostor.device_id = device.device_id
    assert impostor.pending().status_code == 401


def test_signature_covers_the_exact_body(hub: Hub) -> None:
    _, _, device = _linked(hub)
    path = f"/v1/devices/{device.device_id}"
    signed = json.dumps({"push_token": "mine"}).encode()
    swapped = json.dumps({"push_token": "attacker"}).encode()
    resp = hub.client.patch(path, content=swapped, headers=device.headers("PATCH", path, signed))
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "bad_signature"


def test_enrollment_tokens_are_single_use(hub: Hub) -> None:
    _, key = hub.create_app()
    token = hub.enroll(key)
    assert hub.device().register(token).status_code == 201
    second = hub.device().register(token)
    assert second.status_code == 400 and second.json()["error"]["code"] == "invalid_enrollment"


def test_device_can_only_ack_its_own_codes(hub: Hub) -> None:
    _, key, device = _linked(hub)
    _, other_key = hub.create_app(name="GenPrep", slug="genprep")
    other = hub.device()
    other.register(hub.enroll(other_key))
    sent = hub.send(key).json()
    assert other.ack(sent["request_id"]).status_code == 404
    assert device.ack(sent["request_id"]).status_code == 204


def test_device_removal(hub: Hub) -> None:
    _, key, device = _linked(hub)
    path = f"/v1/devices/{device.device_id}"
    resp = hub.client.delete(path, headers=device.headers("DELETE", path, b""))
    assert resp.status_code == 204
    assert device.pending().status_code == 401
    # With no device left, the next code goes by email.
    assert hub.send(key).json()["channel_used"] == "email"


def test_push_token_update(hub: Hub) -> None:
    _, key, device = _linked(hub)
    path = f"/v1/devices/{device.device_id}"
    body = json.dumps({"push_token": "rotated-token", "push_provider": "fcm"}).encode()
    resp = hub.client.patch(path, content=body, headers=device.headers("PATCH", path, body))
    assert resp.status_code == 204
    hub.send(key)
    assert hub.push.sent[-1].to == "rotated-token"


def test_device_limit_per_user(hub: Hub, settings: SettingsWrapper) -> None:
    settings.MAX_DEVICES_PER_USER = 1
    _, key, _ = _linked(hub)
    resp = hub.device().register(hub.enroll(key))
    assert resp.status_code == 409


def test_offline_totp_codes(hub: Hub) -> None:
    _, key, device = _linked(hub, totp_enabled=True)
    assert device.totp_sealed is not None
    secret = device.open(device.totp_sealed)["secret"]
    code = totp(secret)
    resp = hub.verify(key, method="totp", user_ref="u-1", purpose="login", code=code).json()
    assert resp["valid"] is True
    replay = hub.verify(key, method="totp", user_ref="u-1", purpose="login", code=code).json()
    assert replay["valid"] is False  # each time step works once
    wrong = hotp(secret, 1)  # far in the past
    assert hub.verify(key, method="totp", user_ref="u-1", purpose="login", code=wrong).json()["valid"] is False


def test_totp_requires_app_permission(hub: Hub) -> None:
    _, key, _ = _linked(hub)
    resp = hub.verify(key, method="totp", user_ref="u-1", purpose="login", code="123456")
    assert resp.status_code == 403


def test_totp_step_claim_is_atomic(hub: Hub, fake_redis: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from hub.services.totp import claim_step

    device = SimpleNamespace(id="dev-race")
    key = "totp:dev-race:last"
    real_pipeline = fake_redis.pipeline
    raced: list[bool] = []

    def racing_pipeline(*args: Any, **kwargs: Any) -> Any:
        pipe = real_pipeline(*args, **kwargs)
        real_get = pipe.get

        def get(name: str) -> Any:
            value = real_get(name)
            if not raced:  # a parallel request claims the same step between our read and our write
                raced.append(True)
                fake_redis.set(key, 7)
            return value

        pipe.get = get
        return pipe

    monkeypatch.setattr(fake_redis, "pipeline", racing_pipeline)
    assert claim_step(fake_redis, device, 7) is False  # only one of the two requests may win
    monkeypatch.undo()
    assert claim_step(fake_redis, device, 8) is True
    assert claim_step(fake_redis, device, 8) is False


def test_totp_success_keeps_live_code_attempts(hub: Hub) -> None:
    _, key, device = _linked(hub, totp_enabled=True)
    secret = device.open(device.totp_sealed)["secret"]
    assert hub.send(key).status_code == 200  # a sent code is now live for u-1 / login
    for _ in range(2):
        assert hub.verify(key, user_ref="u-1", purpose="login", code="000000").json()["valid"] is False
    assert hub.verify(key, method="totp", user_ref="u-1", purpose="login", code=totp(secret)).json()["valid"] is True
    wrong = hub.verify(key, user_ref="u-1", purpose="login", code="000000").json()
    assert wrong["attempts_left"] == 1  # 5 allowed, 4 used: the TOTP success didn't reset the counter


def test_totp_success_resets_attempts_without_live_code(hub: Hub) -> None:
    _, key, device = _linked(hub, totp_enabled=True)
    secret = device.open(device.totp_sealed)["secret"]
    bad = hotp(secret, 1)
    for _ in range(2):
        assert hub.verify(key, method="totp", user_ref="u-1", purpose="login", code=bad).json()["valid"] is False
    assert hub.verify(key, method="totp", user_ref="u-1", purpose="login", code=totp(secret)).json()["valid"] is True
    wrong = hub.verify(key, method="totp", user_ref="u-1", purpose="login", code=bad).json()
    assert wrong["attempts_left"] == 4
