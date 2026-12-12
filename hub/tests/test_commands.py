"""The management commands operators use (python manage.py ...)."""

from __future__ import annotations

import io
import re
import sys
from typing import Any

import pytest
from django.core.management import CommandError, call_command

from hub.models import AdminUser, ClientApp
from hub.services.admin_auth import verify_password

from .conftest import Hub


def run(*args: Any, stdin: str | None = None, monkeypatch: pytest.MonkeyPatch | None = None) -> str:
    if stdin is not None and monkeypatch is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    out = io.StringIO()
    call_command(*args, stdout=out, stderr=io.StringIO())
    return out.getvalue()


def test_create_admin(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    out = run("create_admin", "--email", "Priya@Company.com", "--name", "Priya", "--password-stdin",
              stdin="correct horse battery\n", monkeypatch=monkeypatch)
    assert "priya@company.com created (admin)" in out
    admin = AdminUser.objects.get()
    assert admin.email == "priya@company.com" and verify_password(admin.password_hash, "correct horse battery")
    assert ClientApp.objects.filter(is_system=True).count() == 1  # the dashboard's own 2FA app

    with pytest.raises(CommandError, match="already exists"):
        run("create_admin", "--email", "priya@company.com", "--name", "P", "--password-stdin",
            stdin="another long password\n", monkeypatch=monkeypatch)
    with pytest.raises(CommandError, match="at least 12"):
        run("create_admin", "--email", "ravi@company.com", "--name", "R", "--password-stdin", stdin="short\n", monkeypatch=monkeypatch)
    # The sign-in code is emailed, so the address must be one the hub can send to.
    with pytest.raises(CommandError, match="sign-in code"):
        run("create_admin", "--email", "admin@verify.test", "--name", "T", "--password-stdin",
            stdin="correct horse battery\n", monkeypatch=monkeypatch)
    with pytest.raises(CommandError, match="email address"):
        run("create_admin", "--email", "+919876543210", "--name", "T", "--password-stdin",
            stdin="correct horse battery\n", monkeypatch=monkeypatch)


def test_create_update_rotate_and_list_apps(hub: Hub) -> None:
    out = run("create_app", "--name", "ERP", "--slug", "erp", "--channels", "email,app", "--purposes", "login,gate_pass")
    key = re.search(r"mtk_[0-9a-f]{8}_[A-Za-z0-9_-]+", out).group(0)  # type: ignore[union-attr]
    assert hub.send(key).status_code == 200

    run("update_app", "--slug", "erp", "--add-channels", "sms", "--remove-purposes", "gate_pass")
    app = ClientApp.objects.get(slug="erp")
    assert app.allowed_channels == ["email", "sms", "app"] and app.allowed_purposes == ["login"]

    rotated = run("rotate_key", "--slug", "erp", "--grace-minutes", "60")
    new_key = re.search(r"mtk_[0-9a-f]{8}_[A-Za-z0-9_-]+", rotated).group(0)  # type: ignore[union-attr]
    assert new_key != key
    assert hub.send(new_key, user_ref="u-2", destination="u2@example.com").status_code == 200
    assert hub.send(key, user_ref="u-3", destination="u3@example.com").status_code == 200  # grace period

    listing = run("list_apps")
    assert "erp" in listing and "channels=email,sms,app" in listing and key not in listing

    with pytest.raises(CommandError):
        run("create_app", "--name", "ERP", "--slug", "erp")


def test_create_app_with_an_existing_key(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Moving an app from the first hub: it keeps its key, which is never printed."""
    existing = "mtk_1a2b3c4d_" + "k" * 43
    monkeypatch.setenv("DEMO_ERP_API_KEY", existing)
    out = run("create_app", "--name", "Demo ERP", "--slug", "demo-erp", "--channels", "app", "--purposes", "gate_pass",
              "--key-from-env", "DEMO_ERP_API_KEY")
    assert existing not in out and "mtk_1a2b3c4d" in out
    sent = hub.client.post(
        "/v1/otp/send", json={"user_ref": "parent-1", "purpose": "gate_pass", "channel": "app"}, headers={"X-API-Key": existing}
    )
    assert sent.status_code == 200, sent.text
    monkeypatch.delenv("DEMO_ERP_API_KEY")
    with pytest.raises(CommandError, match="not set"):
        run("create_app", "--name", "Other", "--slug", "other", "--key-from-env", "DEMO_ERP_API_KEY")


def test_gen_secrets_prints_strong_values() -> None:
    out = run("gen_secrets")
    values = dict(line.split("=", 1) for line in out.splitlines())
    assert set(values) == {"OTP_PEPPER", "ENCRYPTION_KEY", "LOOKUP_KEY", "SESSION_SECRET", "WEBHOOK_SECRET"}
    assert all(len(v) >= 32 for v in values.values())


def test_send_test_email(hub: Hub, settings: Any, mailoutbox: list[Any]) -> None:
    settings.EMAIL_FROM = "MT OTP Hub <otp@mt-company.in>"
    out = run("send_test_email", "Priya@Company.com")
    [msg] = mailoutbox
    assert msg.to == ["priya@company.com"] and msg.subject == "MT OTP Hub test email"
    assert "Sent to priya@company.com" in out and "smtp.hub.test" in out
    assert settings.EMAIL_HOST_PASSWORD not in out or not settings.EMAIL_HOST_PASSWORD
    with pytest.raises(CommandError, match="email address"):
        run("send_test_email", "+919876543210")
    settings.SMTP_HOST = ""
    with pytest.raises(CommandError, match="SMTP_HOST is empty"):
        run("send_test_email", "priya@company.com")
