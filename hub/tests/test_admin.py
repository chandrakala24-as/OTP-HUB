"""Admin dashboard API: company login + 2FA through the hub, apps/keys/rules, logs, stats."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_django import Settings as SettingsWrapper

from hub.models import ClientApp
from hub.services import registry
from hub.services.totp import totp

from .conftest import Hub

CSRF = {"X-Requested-With": "mt-otp-dashboard"}


def sign_in(hub: Hub, email: str = "admin@company.com", password: str = "correct horse battery") -> dict[str, Any]:
    resp = hub.client.post("/admin/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    login = resp.json()
    code = hub.email.last_code()
    verify = hub.client.post("/admin/auth/verify", json={"challenge": login["challenge"], "code": code})
    assert verify.json()["valid"] is True, verify.text
    return login


def test_login_requires_password_and_hub_otp(hub: Hub) -> None:
    hub.create_admin()
    bad = hub.client.post("/admin/auth/login", json={"email": "admin@company.com", "password": "wrong"})
    assert bad.status_code == 401
    unknown = hub.client.post("/admin/auth/login", json={"email": "who@company.com", "password": "wrong"})
    assert unknown.status_code == 401 and unknown.json() == bad.json()

    assert hub.client.get("/admin/me").status_code == 401
    login = sign_in(hub)
    assert login["channel_used"] == "email"  # no MT Authenticator linked yet
    assert hub.email.sent[-1].app_name == "MT OTP Hub Admin"
    me = hub.client.get("/admin/me")
    assert me.json()["email"] == "admin@company.com"


def test_session_cookie_is_locked_down_and_revoked_on_sign_out(hub: Hub) -> None:
    hub.create_admin()
    resp = hub.client.post(
        "/admin/auth/login", json={"email": "admin@company.com", "password": "correct horse battery"}
    ).json()
    verify = hub.client.post("/admin/auth/verify", json={"challenge": resp["challenge"], "code": hub.email.last_code()})
    cookie = verify.headers["set-cookie"].strip()
    assert cookie.startswith("mt_admin_session=")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie
    session = hub.client.cookies["mt_admin_session"]
    assert hub.client.get("/admin/me").status_code == 200

    assert hub.client.post("/admin/auth/logout", headers=CSRF).status_code == 204
    hub.client.cookies.set("mt_admin_session", session, domain="hub.test")  # replay the old cookie
    assert hub.client.get("/admin/me").status_code == 401


def test_wrong_2fa_code_is_counted(hub: Hub) -> None:
    hub.create_admin()
    login = hub.client.post(
        "/admin/auth/login", json={"email": "admin@company.com", "password": "correct horse battery"}
    ).json()
    code = hub.email.last_code()
    wrong = "000000" if code != "000000" else "111111"
    resp = hub.client.post("/admin/auth/verify", json={"challenge": login["challenge"], "code": wrong}).json()
    assert resp["valid"] is False and resp["attempts_left"] == 4
    assert hub.client.get("/admin/me").status_code == 401


def test_csrf_header_and_viewer_role(hub: Hub) -> None:
    hub.create_admin()
    hub.create_admin(email="viewer@company.com", role="viewer")
    sign_in(hub)
    no_csrf = hub.client.post("/admin/apps", json={"name": "ERP", "slug": "erp"})
    assert no_csrf.status_code == 403
    hub.client.post("/admin/auth/logout", headers=CSRF)
    assert hub.client.get("/admin/me").status_code == 401

    hub.redis.flushall()  # clear the admin login cooldown between users
    sign_in(hub, email="viewer@company.com")
    assert hub.client.get("/admin/apps").status_code == 200
    denied = hub.client.post("/admin/apps", json={"name": "ERP", "slug": "erp"}, headers=CSRF)
    assert denied.status_code == 403


def test_app_and_key_management(hub: Hub) -> None:
    hub.create_admin()
    sign_in(hub)
    created = hub.client.post(
        "/admin/apps",
        json={"name": "ERP", "slug": "erp", "allowed_channels": ["email"], "allowed_purposes": ["login", "payment"]},
        headers=CSRF,
    )
    assert created.status_code == 201, created.text
    app = created.json()["app"]
    key = created.json()["api_key"]
    assert key.startswith(app["api_key_prefix"])
    assert hub.send(key).status_code == 200

    # Rules can be tightened, never loosened.
    loose = hub.client.put(
        f"/admin/apps/{app['id']}/rules/login",
        json={"ttl_seconds": 900, "max_attempts": 5, "resend_wait_seconds": 60, "max_per_hour": 5},
        headers=CSRF,
    )
    assert loose.status_code == 422 and loose.json()["error"]["code"] == "rule_not_tighter"
    tight = hub.client.put(
        f"/admin/apps/{app['id']}/rules/login",
        json={"ttl_seconds": 120, "max_attempts": 3, "resend_wait_seconds": 90, "max_per_hour": 4},
        headers=CSRF,
    )
    assert tight.json()["rules"]["login"]["custom"] is True
    hub.clear_cooldown(app["id"], user_ref="other")
    assert hub.send(key, user_ref="other", destination="o@example.com").json()["expires_in"] == 120

    # Rotation with a grace period keeps the old key working for a while.
    rotated = hub.client.post(f"/admin/apps/{app['id']}/rotate-key", json={"grace_minutes": 60}, headers=CSRF)
    new_key = rotated.json()["api_key"]
    assert hub.send(key, user_ref="g1", destination="g1@example.com").status_code == 200
    assert hub.send(new_key, user_ref="g2", destination="g2@example.com").status_code == 200
    hub.client.post(f"/admin/apps/{app['id']}/rotate-key", json={"grace_minutes": 0}, headers=CSRF)
    assert hub.send(new_key, user_ref="g3", destination="g3@example.com").status_code == 401

    # Suspend
    patched = hub.client.patch(f"/admin/apps/{app['id']}", json={"status": "suspended"}, headers=CSRF)
    assert patched.json()["status"] == "suspended"


def test_admin_input_is_validated_before_lookups(hub: Hub) -> None:
    hub.create_admin()
    sign_in(hub)
    assert hub.client.get("/admin/apps/not-a-uuid").status_code in (404, 422)
    missing = "00000000-0000-0000-0000-000000000000"
    assert hub.client.get(f"/admin/apps/{missing}").status_code == 404
    bad = hub.client.patch(f"/admin/apps/{missing}", json={"status": "sleeping"}, headers=CSRF)
    assert bad.status_code == 422
    duplicate = {"name": "ERP", "slug": "erp", "allowed_channels": ["email"], "allowed_purposes": ["login"]}
    assert hub.client.post("/admin/apps", json=duplicate, headers=CSRF).status_code == 201
    assert hub.client.post("/admin/apps", json=duplicate, headers=CSRF).status_code == 409


def test_logs_stats_blocked_devices(hub: Hub) -> None:
    hub.create_admin()
    app_id, key = hub.create_app()
    sent = hub.send(key, purpose="payment").json()
    code = hub.email.last_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(3):
        hub.verify(key, user_ref="u-1", purpose="payment", code=wrong)
    hub.clear_cooldown(app_id)
    ok = hub.send(key, user_ref="u-2", destination="u2@example.com").json()
    hub.verify(key, request_id=ok["request_id"], code=hub.email.last_code())

    sign_in(hub)
    stats = hub.client.get("/admin/stats?hours=24").json()
    erp = next(a for a in stats["by_app"] if a["name"] == "ERP")
    assert erp["requests"] == 2 and erp["verified"] == 1
    assert stats["totals"]["locked"] == 1 and stats["blocked_now"] == 1
    assert stats["timeseries"] and stats["rates"]["success"] is not None

    logs = hub.client.get(f"/admin/requests?app_id={app_id}").json()["items"]
    assert {r["status"] for r in logs} == {"locked", "verified"}
    detail = hub.client.get(f"/admin/requests/{sent['request_id']}").json()
    assert detail["user"]["email"].startswith("u") and "*" in detail["user"]["email"]
    assert [e["event"] for e in detail["events"]][-1] == "locked"

    blocked = hub.client.get("/admin/blocked").json()
    assert blocked[0]["user_ref"] == "u-1" and blocked[0]["purpose"] == "payment"
    unlock = hub.client.post(
        "/admin/blocked/unlock", json={"app_id": app_id, "purpose": "payment", "user_ref": "u-1"}, headers=CSRF
    )
    assert unlock.status_code == 204
    assert hub.client.get("/admin/blocked").json() == []

    device = hub.device()
    device.register(hub.enroll(key))
    devices = hub.client.get("/admin/devices").json()
    assert devices[0]["user_ref"] == "u-1" and devices[0]["status"] == "active"
    assert hub.client.delete(f"/v1/devices/{device.device_id}", headers=CSRF).status_code == 204
    assert hub.client.get("/admin/devices?status=active").json() == []


def test_admin_2fa_by_push_and_totp(hub: Hub) -> None:
    hub.create_admin()
    sign_in(hub)
    enrollment = hub.client.post("/admin/me/device-enrollment", headers=CSRF).json()
    assert enrollment["enrollment_uri"].startswith("mtauth://enroll?")
    device = hub.device()
    assert device.register(enrollment["enrollment_token"]).status_code == 201
    hub.client.post("/admin/auth/logout", headers=CSRF)
    hub.redis.flushall()

    login = hub.client.post(
        "/admin/auth/login", json={"email": "admin@company.com", "password": "correct horse battery"}
    ).json()
    assert login["channel_used"] == "push" and login["totp_available"] is True
    assert device.totp_sealed is not None
    secret = device.open(device.totp_sealed)["secret"]
    resp = hub.client.post("/admin/auth/verify", json={"challenge": login["challenge"], "code": totp(secret), "method": "totp"})
    assert resp.json()["valid"] is True
    assert hub.client.get("/admin/me").status_code == 200


def test_admins_manage_only_their_own_phones(hub: Hub) -> None:
    hub.create_admin()
    hub.create_admin(email="viewer@company.com", role="viewer")
    sign_in(hub, email="viewer@company.com")
    phones = []
    for _ in range(2):
        enrollment = hub.client.post("/admin/me/device-enrollment", headers=CSRF).json()
        phone = hub.device()
        assert phone.register(enrollment["enrollment_token"]).status_code == 201
        phones.append(phone)
    assert {d["id"] for d in hub.client.get("/admin/me/devices").json()} == {p.device_id for p in phones}

    # A viewer can't use the general removal route, but can remove their own phone.
    assert hub.client.delete(f"/admin/devices/{phones[0].device_id}", headers=CSRF).status_code == 403
    assert hub.client.delete(f"/admin/me/devices/{phones[0].device_id}", headers=CSRF).status_code == 204
    assert hub.client.delete(f"/admin/me/devices/{phones[0].device_id}", headers=CSRF).status_code == 404
    assert [d["id"] for d in hub.client.get("/admin/me/devices").json()] == [phones[1].device_id]

    # Another admin can't remove it through /me.
    hub.client.post("/admin/auth/logout", headers=CSRF)
    hub.redis.flushall()
    sign_in(hub)
    assert hub.client.get("/admin/me/devices").json() == []
    assert hub.client.delete(f"/admin/me/devices/{phones[1].device_id}", headers=CSRF).status_code == 404
    active = hub.client.get("/admin/devices?status=active").json()
    assert [d["id"] for d in active] == [phones[1].device_id]


def test_admin_app_creation_tolerates_a_concurrent_worker(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Several web workers starting on a fresh database may all try to create the system app; the
    losers must carry on with the winner's. Simulate losing: every lookup misses the winner's row,
    so the insert hits the unique constraint."""
    winner = registry.ensure_admin_app()
    real_filter = ClientApp.objects.filter
    monkeypatch.setattr(ClientApp.objects, "filter", lambda *a, **k: real_filter(*a, **k).none())
    loser = registry.ensure_admin_app()
    monkeypatch.undo()
    assert loser.pk == winner.pk
    assert ClientApp.objects.filter(is_system=True).count() == 1


def test_config_shows_the_address_the_hub_sees(hub: Hub, settings: SettingsWrapper) -> None:
    hub.create_admin()
    sign_in(hub)
    network = hub.client.get("/admin/config").json()["network"]
    assert network["client_ip"] == "127.0.0.1" and network["trusted_proxy_count"] == 0

    settings.TRUSTED_PROXY_COUNT = 1  # behind Render's proxy: trust only the entry it appended
    forwarded = {"X-Forwarded-For": "198.51.100.66, 203.0.113.9"}
    network = hub.client.get("/admin/config", headers=forwarded).json()["network"]
    assert network["client_ip"] == "203.0.113.9"

    settings.CLIENT_IP_HEADER = "CF-Connecting-IP"
    network = hub.client.get("/admin/config", headers={**forwarded, "CF-Connecting-IP": "192.0.2.44"}).json()["network"]
    assert network["client_ip"] == "192.0.2.44" and network["client_ip_header"] == "CF-Connecting-IP"
