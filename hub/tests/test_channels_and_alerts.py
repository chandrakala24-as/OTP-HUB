"""Channel adapters against mocked provider APIs, spike alerts, and the shipped configuration."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.utils import timezone
from pytest_django import Settings as SettingsWrapper

from hub.channels import push as push_module
from hub.channels.base import DeliveryError, OutboundMessage
from hub.channels.email import SmtpEmailAdapter
from hub.channels.push import FcmProvider, PushAdapter, read_secret
from hub.channels.sms import Fast2SmsProvider, Msg91Provider, SmsAdapter, TwilioProvider
from hub.channels.whatsapp import WhatsAppAdapter
from hub.models import Alert, AppUser, OtpRequest
from hub.services.alerts import check_alerts

from .conftest import Hub

HUB_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = HUB_DIR.parent


def _msg(**kw: Any) -> OutboundMessage:
    base: dict[str, Any] = dict(
        request_id="r-1", channel="sms", to="+919876543210", app_name="ERP", purpose="login", expires_in=300, code="482913"
    )
    base.update(kw)
    return OutboundMessage(**base)


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_twilio_provider(settings: SettingsWrapper) -> None:
    settings.TWILIO_ACCOUNT_SID = "AC1"
    settings.TWILIO_AUTH_TOKEN = "t"
    settings.TWILIO_FROM_NUMBER = "+15005550006"
    settings.PUBLIC_BASE_URL = "https://hub.example"
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["form"] = dict(httpx.QueryParams(request.content.decode()))
        return httpx.Response(201, json={"sid": "SM123"})

    http = _client(handler)
    adapter = SmsAdapter(TwilioProvider(http), settings.SMS_TEMPLATE, http)
    result = adapter.deliver(_msg())
    assert result.provider_ref == "SM123"
    assert "482913" in seen["form"]["Body"] and seen["form"]["StatusCallback"] == "https://hub.example/v1/webhooks/twilio"


def test_msg91_and_fast2sms_providers(settings: SettingsWrapper) -> None:
    settings.MSG91_AUTH_KEY = "k"
    settings.MSG91_TEMPLATE_ID = "tpl"

    def msg91(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["recipients"][0]["mobiles"] == "919876543210" and body["recipients"][0]["otp"] == "482913"
        assert request.headers["authkey"] == "k"
        return httpx.Response(200, json={"type": "success", "message": "req-1"})

    assert Msg91Provider(_client(msg91)).send(_msg(), "") == "req-1"

    settings.FAST2SMS_API_KEY = "k"
    settings.FAST2SMS_SENDER_ID = "MTECH"
    settings.FAST2SMS_MESSAGE_ID = "123"

    def f2s(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["route"] == "dlt" and body["numbers"] == "9876543210" and body["variables_values"].startswith("482913|")
        return httpx.Response(200, json={"return": True, "request_id": "f-1"})

    provider = Fast2SmsProvider(_client(f2s))
    assert provider.send(_msg(), "") == "f-1"
    with pytest.raises(DeliveryError):
        provider.send(_msg(to="+15005550006"), "")


def test_sms_provider_errors_become_delivery_errors(settings: SettingsWrapper) -> None:
    settings.MSG91_AUTH_KEY = "k"
    settings.MSG91_TEMPLATE_ID = "tpl"
    provider = Msg91Provider(_client(lambda request: httpx.Response(400, json={"type": "error"})))
    with pytest.raises(DeliveryError) as rejected:
        provider.send(_msg(), "")
    assert rejected.value.permanent is True

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    http = _client(down)
    with pytest.raises(DeliveryError):
        SmsAdapter(Msg91Provider(http), "", http).deliver(_msg())


def test_whatsapp_adapter_uses_auth_template(settings: SettingsWrapper) -> None:
    settings.WHATSAPP_PROVIDER = "meta"
    settings.WHATSAPP_TOKEN = "t"
    settings.WHATSAPP_PHONE_NUMBER_ID = "pn"
    settings.WHATSAPP_TEMPLATE_NAME = "otp_auth"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["template"]["name"] == "otp_auth" and body["to"] == "919876543210"
        assert body["template"]["components"][0]["parameters"][0]["text"] == "482913"
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    adapter = WhatsAppAdapter(http=_client(handler))
    assert adapter.deliver(_msg(channel="whatsapp")).provider_ref == "wamid.1"


def test_fcm_push_carries_no_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(push_module, "_fcm_token_cache", {})
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    sa = {"client_email": "hub@proj.iam.gserviceaccount.com", "private_key": pem, "project_id": "proj", "token_uri": "https://oauth2.example/token"}
    sent: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.example":
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
        sent["body"] = json.loads(request.content)
        assert request.headers["authorization"] == "Bearer at"
        return httpx.Response(200, json={"name": "projects/proj/messages/1"})

    adapter = PushAdapter({"fcm": FcmProvider(sa, None, _client(handler))}, log_mode=False)
    result = adapter.deliver(_msg(channel="push", to="fcm-token", code=None, device_id="d1", push_provider="fcm"))
    assert result.provider_ref == "projects/proj/messages/1"
    message = sent["body"]["message"]
    assert message["notification"]["body"] == "You have a new code for ERP login."
    assert "482913" not in json.dumps(sent["body"])
    with pytest.raises(AssertionError):
        adapter.deliver(_msg(channel="push", code="482913", push_provider="fcm"))


def test_email_has_code_in_body_not_subject(settings: SettingsWrapper, mailoutbox: list[Any]) -> None:
    settings.EMAIL_FROM = "MT <otp@mt.example>"
    adapter = SmtpEmailAdapter()
    result = adapter.deliver(_msg(channel="email", to="a@b.com"))
    [msg] = mailoutbox
    assert msg.to == ["a@b.com"] and msg.from_email == "MT <otp@mt.example>"
    assert "482913" not in msg.subject and msg.extra_headers["X-MT-OTP-Request"] == "r-1"
    assert "482913" in msg.body
    assert msg.alternatives and "482913" in msg.alternatives[0][0]
    assert result.provider_ref == msg.extra_headers["Message-ID"] and msg.extra_headers["Message-ID"].endswith("@mt.example>")


def test_send_spike_alert(hub: Hub, settings: SettingsWrapper) -> None:
    settings.ALERT_MIN_SENDS = 5
    settings.ALERT_EMAILS = ["security@company.com"]
    app_id, _ = hub.create_app()
    user = AppUser.objects.create(app_id=app_id, user_ref="x")
    OtpRequest.objects.bulk_create([
        OtpRequest(app_id=app_id, user=user, purpose="login", status="sent", expires_at=timezone.now() + timedelta(minutes=5))
        for _ in range(8)
    ])
    created = check_alerts()
    kinds = {(a.kind, a.app_id is None) for a in created}
    assert ("send_spike", True) in kinds and ("send_spike", False) in kinds
    assert check_alerts() == []  # de-duplicated within the cooldown
    assert Alert.objects.count() == 2
    notices = [m for m in hub.email.sent if m.request_id == "notice"]
    assert len(notices) == 2 and notices[0].to == "security@company.com"


def test_push_secrets_empty_means_unset_and_missing_files_fail_clearly(tmp_path: Path) -> None:
    key = tmp_path / "key.p8"
    key.write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")
    assert read_secret("", str(key), "APNS_PRIVATE_KEY_FILE") == "-----BEGIN PRIVATE KEY-----"
    assert read_secret("inline", str(key), "APNS_PRIVATE_KEY_FILE") == "inline"
    assert read_secret(None, "", "APNS_PRIVATE_KEY_FILE") is None
    with pytest.raises(RuntimeError, match="APNS_PRIVATE_KEY_FILE"):
        read_secret(None, str(tmp_path / "missing.p8"), "APNS_PRIVATE_KEY_FILE")


def _example_env() -> dict[str, str]:
    """The repository's .env.example, read the way the hub reads .env."""
    values: dict[str, str] = {}
    for raw in (REPO_DIR / ".env.example").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip()
        if " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[name.strip()] = value.strip("\"'")
    return values


PROBE = """
import json, django
django.setup()
from django.conf import settings
from hub.channels import build_channels
channels = build_channels()
print(json.dumps({
    "production": settings.IS_PRODUCTION, "queue": settings.QUEUE_MODE, "docs": settings.DOCS_ENABLED,
    "alert_emails": settings.ALERT_EMAILS, "channels": sorted(channels.adapters),
    "engine": settings.DATABASES["default"]["ENGINE"], "sslmode": settings.DATABASES["default"]["OPTIONS"].get("sslmode"),
    "session_engine": settings.SESSION_ENGINE, "cookie_secure": settings.SESSION_COOKIE_SECURE,
}))
"""


def test_env_example_is_a_valid_production_config() -> None:
    """The shipped .env.example, once its secrets are filled in, starts the hub in production,
    and its empty provider settings count as "not configured" rather than crashing start-up."""
    example = _example_env()
    assert example["ENVIRONMENT"] == "production"
    env = {k: v for k, v in os.environ.items() if k not in example}
    env.update(example)
    env.update({name: os.urandom(24).hex() for name in ("OTP_PEPPER", "LOOKUP_KEY", "SESSION_SECRET", "WEBHOOK_SECRET")})
    env["ENCRYPTION_KEY"] = base64.b64encode(os.urandom(32)).decode()
    # The SMTP login and sender are secrets too: production won't start without real ones.
    env.update({"SMTP_USERNAME": "AKIAEXAMPLE", "SMTP_PASSWORD": "smtp-secret", "EMAIL_FROM": "MT OTP Hub <otp@mt-company.in>"})
    env["DATABASE_URL"] = "postgresql://postgres.abcdefghijklmnopqrst:p%40ss@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    env["REDIS_URL"] = "redis://default:secret@redis-12345.c1.ap-south-1-1.ec2.redns.redis-cloud.com:12345/0"
    env["DJANGO_SETTINGS_MODULE"] = "otphub.settings"
    env["OTPHUB_DOTENV"] = "off"  # only the example's values, never the developer's .env
    env.pop("RENDER", None)
    done = subprocess.run([sys.executable, "-c", PROBE], cwd=HUB_DIR, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    probe = json.loads(done.stdout.strip().splitlines()[-1])
    assert probe["production"] is True and probe["queue"] == "celery"
    assert probe["engine"] == "django.db.backends.postgresql" and probe["sslmode"] == "require"
    assert probe["session_engine"].endswith(".cache") and probe["cookie_secure"] is True
    assert probe["alert_emails"] == ["security@example.com"]
    assert "push" not in probe["channels"]  # live mode, but no FCM/APNs credentials yet
    assert "email" in probe["channels"] and "sms" not in probe["channels"]


def test_production_refuses_placeholder_secrets() -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("OTP_PEPPER", "ENCRYPTION_KEY", "LOOKUP_KEY")}
    env.update({
        "ENVIRONMENT": "production", "DJANGO_SETTINGS_MODULE": "otphub.settings", "OTPHUB_DOTENV": "off",
        "DATABASE_URL": "postgresql://u:p@db.example.supabase.co:5432/postgres", "QUEUE_MODE": "celery",
    })
    done = subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"], cwd=HUB_DIR, env=env, capture_output=True, text=True, timeout=120
    )
    assert done.returncode != 0 and "Production needs real secrets" in done.stderr


def test_placeholders_and_bad_urls_are_explained() -> None:
    def start(**overrides: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "REDIS_URL", "ENVIRONMENT")}
        env.update({"DJANGO_SETTINGS_MODULE": "otphub.settings", "OTPHUB_DOTENV": "off", **overrides})
        return subprocess.run(
            [sys.executable, "-c", "import django; django.setup()"], cwd=HUB_DIR, env=env, capture_output=True, text=True, timeout=120
        )

    example = _example_env()
    placeholder = start(DATABASE_URL=example["DATABASE_URL"])
    assert placeholder.returncode != 0 and "DATABASE_URL still has placeholders" in placeholder.stderr
    unescaped = start(DATABASE_URL="postgresql://postgres.ref:[pa:ss@aws-0-x.pooler.supabase.com:5432/postgres")
    assert unescaped.returncode != 0 and "percent-encode" in unescaped.stderr
    redis = start(REDIS_URL=example["REDIS_URL"])
    assert redis.returncode != 0 and "REDIS_URL still has placeholders" in redis.stderr
    # The secrets generator works before anything is configured.
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "REDIS_URL")}
    env.update({"OTPHUB_DOTENV": "off", "ENVIRONMENT": "production", "DATABASE_URL": example["DATABASE_URL"]})
    done = subprocess.run([sys.executable, "manage.py", "gen_secrets"], cwd=HUB_DIR, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert [line.split("=", 1)[0] for line in done.stdout.splitlines()] == [
        "OTP_PEPPER", "ENCRYPTION_KEY", "LOOKUP_KEY", "SESSION_SECRET", "WEBHOOK_SECRET"
    ]


def _production_start(**overrides: str) -> subprocess.CompletedProcess[str]:
    example = _example_env()
    env = {k: v for k, v in os.environ.items() if k not in example}
    env.update(example)
    env.update({name: os.urandom(24).hex() for name in ("OTP_PEPPER", "LOOKUP_KEY", "SESSION_SECRET", "WEBHOOK_SECRET")})
    env["ENCRYPTION_KEY"] = base64.b64encode(os.urandom(32)).decode()
    env["DATABASE_URL"] = "postgresql://postgres.abcdefghijklmnopqrst:p%40ss@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
    env["REDIS_URL"] = "redis://default:secret@redis-12345.c1.ap-south-1-1.ec2.redns.redis-cloud.com:12345/0"
    env.update({"SMTP_USERNAME": "user", "SMTP_PASSWORD": "Zq9-smtp-secret", "EMAIL_FROM": "MT <otp@mt-company.in>"})
    env.update({"DJANGO_SETTINGS_MODULE": "otphub.settings", "OTPHUB_DOTENV": "off", **overrides})
    env.pop("RENDER", None)
    return subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"], cwd=HUB_DIR, env=env, capture_output=True, text=True, timeout=120
    )


@pytest.mark.parametrize(
    ("overrides", "complaint"),
    [
        ({"SMTP_HOST": "mailpit", "SMTP_PORT": "1025", "SMTP_STARTTLS": "false"}, "local mail catcher"),
        ({"SMTP_HOST": ""}, "SMTP_HOST is empty"),
        ({"SMTP_USERNAME": "", "SMTP_PASSWORD": ""}, "SMTP_USERNAME and SMTP_PASSWORD are empty"),
        ({"SMTP_PASSWORD": ""}, "set both SMTP_USERNAME and SMTP_PASSWORD"),
        ({"SMTP_STARTTLS": "false"}, "SMTP_STARTTLS or SMTP_SSL must be true"),
        ({"SMTP_PORT": "465"}, "port 465 needs SMTP_SSL=true"),
        ({"EMAIL_FROM": "MT OTP Hub <no-reply@example.com>"}, "needs a real sender address"),
    ],
)
def test_production_refuses_email_that_cant_reach_real_inboxes(overrides: dict[str, str], complaint: str) -> None:
    done = _production_start(**overrides)
    assert done.returncode != 0 and "Email can't reach real inboxes" in done.stderr and complaint in done.stderr
    assert "Zq9-smtp-secret" not in done.stderr.split("ImproperlyConfigured:")[-1]  # never echoes the password


def test_production_accepts_a_real_provider_and_an_internal_relay() -> None:
    assert _production_start(SMTP_HOST="smtp.gmail.com").returncode == 0
    assert _production_start(SMTP_HOST="smtp.gmail.com", SMTP_PORT="465", SMTP_SSL="true").returncode == 0
    relay = _production_start(
        SMTP_HOST="relay.corp.internal", SMTP_PORT="25", SMTP_STARTTLS="false",
        SMTP_USERNAME="", SMTP_PASSWORD="", SMTP_ALLOW_INSECURE="true",
    )
    assert relay.returncode == 0, relay.stderr[-2000:]
    assert _production_start(EMAIL_ENABLED="false", SMTP_HOST="").returncode == 0


def test_email_channel_is_off_without_smtp_host(settings: SettingsWrapper) -> None:
    from hub.channels.email import build_email_adapter

    settings.EMAIL_CONFIGURED = False
    assert build_email_adapter() is None
    settings.EMAIL_CONFIGURED = True
    assert isinstance(build_email_adapter(), SmtpEmailAdapter)


def test_smtp_login_failure_is_explained(settings: SettingsWrapper, monkeypatch: pytest.MonkeyPatch) -> None:
    import smtplib

    from hub.channels import email as email_module
    from hub.channels.base import DeliveryError

    class Refusing:
        def __enter__(self) -> None:
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")

        def __exit__(self, *exc: object) -> None:
            return None

    settings.EMAIL_HOST = "smtp.gmail.com"
    monkeypatch.setattr(email_module, "get_connection", lambda **kw: Refusing())
    with pytest.raises(DeliveryError, match="SMTP login refused by smtp.gmail.com") as caught:
        SmtpEmailAdapter().deliver(_msg(channel="email", to="a@b.com"))
    assert "482913" not in caught.value.reason and not caught.value.permanent


def test_reply_to(settings: SettingsWrapper, mailoutbox: list[Any]) -> None:
    settings.EMAIL_REPLY_TO = "helpdesk@mt.example"
    SmtpEmailAdapter().deliver(_msg(channel="email", to="a@b.com"))
    assert mailoutbox[0].reply_to == ["helpdesk@mt.example"]
