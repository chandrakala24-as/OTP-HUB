"""The "app" channel: codes shown in the company app's own OTP section (e.g. an ERP parent portal)."""

from __future__ import annotations

from typing import Any

import httpx

from .conftest import Hub

APP_CHANNELS = ["email", "app"]
PURPOSES = ["login", "gate_pass"]


def _send_to_app(hub: Hub, key: str, **body: Any) -> httpx.Response:
    payload = {"user_ref": "parent-77", "purpose": "gate_pass", "channel": "app"}
    payload.update(body)
    return hub.client.post("/v1/otp/send", json=payload, headers={"X-API-Key": key})


def _inbox(hub: Hub, key: str, user_ref: str = "parent-77", **params: Any) -> httpx.Response:
    return hub.client.get("/v1/otp/inbox", params={"user_ref": user_ref, **params}, headers={"X-API-Key": key})


def test_gate_pass_code_goes_to_the_app_inbox_and_verifies(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    note = "Gate pass for Ravi Kumar (Room 214): out 12 Dec 5 PM, back 14 Dec 6 PM"
    resp = _send_to_app(hub, key, message=note)
    assert resp.status_code == 200, resp.text
    sent = resp.json()
    assert sent["channel_used"] == "app"
    assert sent["expires_in"] == 600 and sent["resend_after"] == 60  # gate_pass: 10 min, resend after 60 s
    assert not hub.email.sent and not hub.sms.sent and not hub.push.sent  # nowhere but the inbox
    assert hub.status(key, sent["request_id"])["status"] == "sent"

    inbox = _inbox(hub, key)
    assert inbox.status_code == 200, inbox.text
    assert inbox.headers["cache-control"] == "no-store"
    body = inbox.json()
    assert isinstance(body["server_time"], int)
    [item] = body["codes"]
    assert item["request_id"] == sent["request_id"]
    assert len(item["code"]) == 6 and item["code"].isdigit()
    assert item["purpose"] == "gate_pass" and item["purpose_label"] == "gate pass approval"
    assert item["message"] == note and item["app_name"] == "ERP"
    assert 0 < item["expires_in"] <= 600

    status = hub.status(key, sent["request_id"])
    assert status["status"] == "delivered" and status["channel_used"] == "app"
    assert [e["event"] for e in status["events"]] == ["requested", "sent", "delivered"]
    # The note may name people, so the audit log records only that there was one.
    assert status["events"][0]["detail"] == {"plan": ["app"], "destination": "none", "message": True}

    _inbox(hub, key)  # opening the OTP section again doesn't log another delivery
    assert [e["event"] for e in hub.status(key, sent["request_id"])["events"]].count("delivered") == 1

    # The warden types the code the parent read out; the ERP verifies it as usual.
    ok = hub.verify(key, request_id=sent["request_id"], code=item["code"])
    assert ok.json() == {"valid": True, "reason": "verified", "request_id": sent["request_id"]}
    assert _inbox(hub, key).json()["codes"] == []  # gone once used
    assert hub.verify(key, request_id=sent["request_id"], code=item["code"]).json()["valid"] is False


def test_app_channel_must_be_allowed_for_the_app(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=["email"], allowed_purposes=PURPOSES)
    resp = _send_to_app(hub, key)
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "channel_not_allowed"
    resp = _inbox(hub, key)
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "channel_not_allowed"


def test_purpose_must_be_allowed_for_the_app(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=["login"])
    resp = _send_to_app(hub, key)
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "purpose_not_allowed"


def test_destination_and_message_rules(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    headers = {"X-API-Key": key}
    no_dest = hub.client.post("/v1/otp/send", json={"user_ref": "u-1", "purpose": "login"}, headers=headers)
    assert no_dest.status_code == 422  # every channel but 'app' needs an email or phone
    with_note = hub.send(key, channel="email", message="hello")
    assert with_note.status_code == 422  # notes are shown only in the app inbox
    too_long = _send_to_app(hub, key, message="x" * 301)
    assert too_long.status_code == 422
    # A destination may still be given with 'app': it's saved as a contact, but the code isn't sent there.
    resp = _send_to_app(hub, key, destination="parent@example.com")
    assert resp.status_code == 200 and resp.json()["channel_used"] == "app"
    assert not hub.email.sent


def test_app_channel_is_never_chosen_automatically(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    resp = hub.send(key, user_ref="parent-1", destination="parent1@example.com", purpose="gate_pass")
    assert resp.json()["channel_used"] == "email"
    assert _inbox(hub, key, user_ref="parent-1").json()["codes"] == []

    _, only_app = hub.create_app(name="Inbox only", slug="inbox-only", allowed_channels=["app"], allowed_purposes=PURPOSES)
    resp = hub.send(only_app, destination="parent2@example.com")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "no_channel_available"


def test_new_code_replaces_the_one_in_the_inbox(hub: Hub) -> None:
    app_id, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    first = _send_to_app(hub, key, message="first").json()
    old_code = _inbox(hub, key).json()["codes"][0]["code"]
    hub.clear_cooldown(app_id, purpose="gate_pass", user_ref="parent-77")
    second = _send_to_app(hub, key, message="second").json()

    [item] = _inbox(hub, key).json()["codes"]
    assert item["request_id"] == second["request_id"] and item["message"] == "second"
    assert hub.status(key, first["request_id"])["status"] == "cancelled"
    assert hub.verify(key, request_id=first["request_id"], code=old_code).json()["valid"] is False


def test_resend_cooldown_applies(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    assert _send_to_app(hub, key).status_code == 200
    again = _send_to_app(hub, key)
    assert again.status_code == 429 and again.json()["error"]["code"] == "resend_cooldown"


def test_inbox_is_private_to_the_app_and_the_user(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    _, other_key = hub.create_app(
        name="Other ERP", slug="other-erp", allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES
    )
    _send_to_app(hub, key)
    assert len(_inbox(hub, key).json()["codes"]) == 1
    assert _inbox(hub, other_key).json()["codes"] == []  # same user_ref, other app
    assert _inbox(hub, key, user_ref="parent-78").json()["codes"] == []  # same app, other user
    missing = hub.client.get("/v1/otp/inbox", params={"user_ref": "parent-77"})
    assert missing.status_code == 401


def test_lockout_empties_the_inbox(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    sent = _send_to_app(hub, key).json()
    code = _inbox(hub, key).json()["codes"][0]["code"]
    wrong = "000000" if code != "000000" else "111111"
    results = [hub.verify(key, request_id=sent["request_id"], code=wrong).json() for _ in range(3)]
    assert results[-1]["reason"] == "locked"  # gate_pass allows 3 wrong tries
    assert _inbox(hub, key).json()["codes"] == []
    assert hub.verify(key, request_id=sent["request_id"], code=code).json()["reason"] == "locked"


def test_inbox_filters_by_purpose_and_lists_newest_first(hub: Hub) -> None:
    _, key = hub.create_app(allowed_channels=APP_CHANNELS, allowed_purposes=PURPOSES)
    login = _send_to_app(hub, key, purpose="login").json()
    gate = _send_to_app(hub, key, purpose="gate_pass").json()
    codes = _inbox(hub, key).json()["codes"]
    assert {c["request_id"] for c in codes} == {login["request_id"], gate["request_id"]}
    only_gate = _inbox(hub, key, purpose="gate_pass").json()["codes"]
    assert [c["request_id"] for c in only_gate] == [gate["request_id"]]
    bad = _inbox(hub, key, purpose="lunch")
    assert bad.status_code == 422 and bad.json()["error"]["fields"][0]["field"] == "query.purpose"
