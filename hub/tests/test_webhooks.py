"""Provider delivery callbacks: Twilio, MSG91/Fast2SMS, WhatsApp (Meta) and Amazon SES."""

from __future__ import annotations

import hashlib
import hmac
import json
from urllib.parse import urlencode

from hub.api.webhooks import twilio_signature

from .conftest import Hub

FORM = "application/x-www-form-urlencoded"


def _sms_request(hub: Hub, *, allow_whatsapp: bool = True) -> tuple[str, str]:
    channels = ["sms", "whatsapp"] if allow_whatsapp else ["sms"]
    _, key = hub.create_app(allowed_channels=channels)
    sent = hub.send(key, destination="+919876543210").json()
    return key, sent["request_id"]


def _twilio(hub: Hub, params: dict[str, str], signature: str | None = None):  # type: ignore[no-untyped-def]
    sig = signature or twilio_signature("twilio-token", "http://hub.test/v1/webhooks/twilio", params)
    return hub.client.post(
        "/v1/webhooks/twilio", content=urlencode(params), headers={"X-Twilio-Signature": sig, "Content-Type": FORM}
    )


def test_twilio_delivered_callback(hub: Hub) -> None:
    key, rid = _sms_request(hub)
    resp = _twilio(hub, {"MessageSid": "sms-ref-1", "MessageStatus": "delivered"})
    assert resp.json() == {"ok": True, "applied": 1}
    assert hub.status(key, rid)["status"] == "delivered"


def test_twilio_bad_signature(hub: Hub) -> None:
    resp = _twilio(hub, {"MessageSid": "x", "MessageStatus": "delivered"}, signature="nope")
    assert resp.status_code == 401


def test_failed_sms_falls_back_to_whatsapp(hub: Hub) -> None:
    _, rid = _sms_request(hub)
    _twilio(hub, {"MessageSid": "sms-ref-1", "MessageStatus": "undelivered"})
    assert hub.whatsapp.sent and hub.whatsapp.sent[-1].request_id == rid
    assert hub.whatsapp.last_code() == hub.sms.last_code()


def test_failed_sms_with_no_channel_left_marks_the_request_failed(hub: Hub) -> None:
    key, rid = _sms_request(hub, allow_whatsapp=False)
    _twilio(hub, {"MessageSid": "sms-ref-1", "MessageStatus": "failed"})
    assert not hub.whatsapp.sent
    assert hub.status(key, rid)["status"] == "failed"


def test_msg91_requires_token(hub: Hub) -> None:
    _sms_request(hub)
    body = [{"requestId": "sms-ref-1", "status": "1"}]
    assert hub.client.post("/v1/webhooks/msg91", json=body).status_code == 401
    resp = hub.client.post("/v1/webhooks/msg91?token=test-webhook-secret", json=body)
    assert resp.json()["applied"] == 1


def test_unknown_provider_is_not_found(hub: Hub) -> None:
    assert hub.client.post("/v1/webhooks/carrier-pigeon?token=test-webhook-secret", json={}).status_code == 404


def test_whatsapp_signature_and_handshake(hub: Hub) -> None:
    challenge = hub.client.get(
        "/v1/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wa-verify", "hub.challenge": "42"}
    )
    assert challenge.text == "42"
    wrong = hub.client.get(
        "/v1/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "guess", "hub.challenge": "42"}
    )
    assert wrong.status_code == 403
    raw = json.dumps({"entry": [{"changes": [{"value": {"statuses": [{"id": "unknown", "status": "delivered"}]}}]}]}).encode()
    good = "sha256=" + hmac.new(b"wa-secret", raw, hashlib.sha256).hexdigest()
    assert hub.client.post("/v1/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": good}).status_code == 200
    bad = hub.client.post("/v1/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": "sha256=bad"})
    assert bad.status_code == 401


def test_ses_bounce_via_header(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=["email"])
    rid = hub.send(key).json()["request_id"]
    message = {
        "notificationType": "Bounce",
        "mail": {"headers": [{"name": "X-MT-OTP-Request", "value": rid}], "commonHeaders": {"messageId": "<unknown@x>"}},
    }
    envelope = {"Type": "Notification", "Message": json.dumps(message)}
    resp = hub.client.post("/v1/webhooks/ses?token=test-webhook-secret", content=json.dumps(envelope))
    assert resp.json()["applied"] == 1
    assert hub.status(key, rid)["status"] == "failed"


def test_webhook_token_in_header(hub: Hub) -> None:
    _sms_request(hub)
    body = [{"requestId": "sms-ref-1", "status": "1"}]
    bad = hub.client.post("/v1/webhooks/msg91", json=body, headers={"X-Webhook-Token": "guess"})
    assert bad.status_code == 401
    resp = hub.client.post("/v1/webhooks/msg91", json=body, headers={"X-Webhook-Token": "test-webhook-secret"})
    assert resp.json()["applied"] == 1
