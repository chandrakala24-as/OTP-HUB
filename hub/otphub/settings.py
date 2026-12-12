"""Django settings for the MT OTP Hub.

Every value comes from an environment variable, or from the .env file next to manage.py when
running locally (real environment variables win). Names match the first hub's settings, so the
same values carry over. .env.example lists them all.

Storage: Supabase (PostgreSQL) holds everything permanent; Redis 7.4 holds live codes, counters,
lockouts, admin sessions and the Celery delivery queue.
"""

from __future__ import annotations

import base64
import binascii
import os
import ssl
import sys
from email.utils import parseaddr
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

from . import env

BASE_DIR = Path(__file__).resolve().parent.parent
# hub/.env first, then the repository's .env (the one docker-compose.yml uses too).
env.load_dotenv(BASE_DIR / ".env")
env.load_dotenv(BASE_DIR.parent / ".env")

ON_RENDER = bool(os.environ.get("RENDER"))  # Render sets RENDER=true in every service
# `manage.py gen_secrets` is how the secrets are made in the first place, so it runs without them
# (and without a working DATABASE_URL).
_COMMAND = sys.argv[1] if len(sys.argv) > 1 and Path(sys.argv[0]).name == "manage.py" else ""

# --- Basics --------------------------------------------------------------------------------------
ENVIRONMENT = env.get_choice("ENVIRONMENT", ("development", "test", "production"), "development")
IS_PRODUCTION = ENVIRONMENT == "production"
DEBUG = False  # API errors are always JSON; Django's debug pages are never shown
LOG_LEVEL = env.get_str("LOG_LEVEL", "INFO").upper()
# The address company apps, phones and providers use to reach the hub (no trailing slash). Also
# used to check Twilio webhook signatures, so it must match exactly what providers call.
PUBLIC_BASE_URL = (
    env.get_str("PUBLIC_BASE_URL") or env.get_str("RENDER_EXTERNAL_URL") or "http://localhost:8000"
).rstrip("/")
# The API reference at /docs (Swagger UI) and /openapi.json. Turn off if the hub is public.
DOCS_ENABLED = env.get_bool("DOCS_ENABLED", True)

# --- Secrets (all required in production) --------------------------------------------------------
_DEV_PLACEHOLDER = "dev-only-change-me"
_DEV_ENCRYPTION_KEY = "ZGV2LW9ubHktY2hhbmdlLW1lLTMyLWJ5dGUta2V5ISE="
# HMAC key ("pepper") for code hashes. Only HMAC(pepper, request_id:code) is ever stored.
OTP_PEPPER = env.get_str("OTP_PEPPER") or _DEV_PLACEHOLDER
# 32-byte key (base64) for AES-256-GCM: phone/email at rest, delivery plans, the app inbox.
ENCRYPTION_KEY = env.get_str("ENCRYPTION_KEY") or _DEV_ENCRYPTION_KEY
# HMAC key for hashed lookups (email/phone lookup columns, user keys, destination limits).
LOOKUP_KEY = env.get_str("LOOKUP_KEY") or _DEV_PLACEHOLDER
# Signs Django's own tokens; admin sessions live in Redis and are revoked on sign-out.
SESSION_SECRET = env.get_str("SESSION_SECRET") or _DEV_PLACEHOLDER
# Shared token for provider webhooks that have no signature scheme of their own.
WEBHOOK_SECRET = env.get_str("WEBHOOK_SECRET") or _DEV_PLACEHOLDER
SECRET_KEY = SESSION_SECRET


def _weak_secrets() -> list[str]:
    weak = [
        name
        for name in ("OTP_PEPPER", "LOOKUP_KEY", "SESSION_SECRET", "WEBHOOK_SECRET")
        if globals()[name] == _DEV_PLACEHOLDER or len(globals()[name]) < 32
    ]
    try:
        key = base64.b64decode(ENCRYPTION_KEY.replace("-", "+").replace("_", "/") + "=" * (-len(ENCRYPTION_KEY) % 4))
    except (binascii.Error, ValueError):
        key = b""
    if ENCRYPTION_KEY == _DEV_ENCRYPTION_KEY or len(key) != 32:
        weak.append("ENCRYPTION_KEY")
    return weak


# --- Hosts, proxies and the caller's IP ----------------------------------------------------------
_hosts = {urlsplit(PUBLIC_BASE_URL).hostname or "", "localhost", "127.0.0.1", "[::1]"}
_hosts.add(env.get_str("RENDER_EXTERNAL_HOSTNAME"))
_hosts.update(env.get_list("ALLOWED_HOSTS"))
ALLOWED_HOSTS = sorted(h for h in _hosts if h)

# Rate limits per IP need the real client address. Behind a proxy that adds X-Forwarded-For
# (Render's load balancer), TRUSTED_PROXY_COUNT=1 takes the entry that proxy appended (clients
# can't forge it). CLIENT_IP_HEADER names a header set by a trusted proxy instead (for example
# CF-Connecting-IP behind Cloudflare). /admin/config shows the address the hub sees for you.
CLIENT_IP_HEADER = env.get_str("CLIENT_IP_HEADER")
TRUSTED_PROXY_COUNT = env.get_int("TRUSTED_PROXY_COUNT", 1 if ON_RENDER else 0, minimum=0)
if TRUSTED_PROXY_COUNT or CLIENT_IP_HEADER:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- Database: Supabase (PostgreSQL) -------------------------------------------------------------
DATABASE_URL = env.get_str("DATABASE_URL")


def _has_placeholder(value: str) -> bool:
    return "YOUR_" in value or "[YOUR-" in value


if _has_placeholder(DATABASE_URL) and _COMMAND != "gen_secrets":
    raise ImproperlyConfigured(
        "DATABASE_URL still has placeholders (YOUR_...): paste the Transaction pooler URI (port 6543) "
        "from Supabase > Connect, with your database password in it."
    )


def database_settings(url: str) -> dict:
    """Django settings for a postgresql:// URL, tuned for Supabase's direct and pooled connections."""
    config = dj_database_url.parse(
        url,
        conn_max_age=env.get_int("DB_CONN_MAX_AGE", 60, minimum=0),
        conn_health_checks=True,
    )
    if config["ENGINE"] != "django.db.backends.postgresql":
        raise ImproperlyConfigured("DATABASE_URL must be a PostgreSQL (Supabase) connection string")
    options = config.setdefault("OPTIONS", {})
    host = str(config.get("HOST") or "")
    if host.endswith((".supabase.co", ".supabase.com")):
        options.setdefault("sslmode", "require")  # always encrypted to Supabase
    if str(config.get("PORT")) == "6543":
        # Supabase's transaction pooler: no server-side cursors or prepared statements.
        config["DISABLE_SERVER_SIDE_CURSORS"] = True
        options.setdefault("prepare_threshold", None)
    options.setdefault("connect_timeout", 10)
    options.setdefault("application_name", "mt-otp-hub")
    return config


try:
    DATABASES = {"default": database_settings(DATABASE_URL)} if DATABASE_URL else {}
except ValueError as exc:  # dj_database_url.ParseError: placeholders left in, or an unescaped password
    if _COMMAND != "gen_secrets":
        raise ImproperlyConfigured(
            "DATABASE_URL is not a valid connection string. Paste the Transaction pooler URI (port 6543) "
            "from Supabase > Connect and replace the password placeholder with your database password; "
            "percent-encode any @ : / ? # [ ] % in the password (e.g. @ as %40)."
        ) from None
    DATABASES = {}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Redis 7.4: live codes, counters, sessions, delivery queue -----------------------------------
REDIS_URL = env.get_str("REDIS_URL") or "redis://localhost:6379/0"
if _has_placeholder(REDIS_URL) and _COMMAND != "gen_secrets":
    raise ImproperlyConfigured(
        "REDIS_URL still has placeholders (YOUR_...): use your Redis Cloud database's public "
        "endpoint and password, or remove the line to use a local Redis (docker-compose.yml runs one)."
    )
# Connection budget. Redis Cloud's free plan allows 30 connections for all processes together, and a
# pool never shrinks once grown. Each process holds at most: REDIS_MAX_CONNECTIONS for the hub
# (threads beyond that wait for a free one), CELERY_BROKER_POOL_LIMIT for queueing jobs, plus the
# worker's own consumer connections. On Render (1 web process + 1 worker) that is about 15.
REDIS_MAX_CONNECTIONS = env.get_int("REDIS_MAX_CONNECTIONS", 4, minimum=1)
REDIS_POOL_TIMEOUT_SECONDS = env.get_float("REDIS_POOL_TIMEOUT_SECONDS", 10.0)

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "dj",
        # The hub keeps its state through hub.redisconn, not Django's cache; keep this pool small.
        "OPTIONS": {"max_connections": 2, "socket_timeout": 5, "socket_connect_timeout": 5},
    }
}

# --- Admin dashboard sessions (stored in Redis, revoked on sign-out) -----------------------------
ADMIN_APP_SLUG = env.get_str("ADMIN_APP_SLUG", "otp-hub-admin")
ADMIN_SESSION_HOURS = env.get_int("ADMIN_SESSION_HOURS", 8, minimum=1)
ADMIN_COOKIE_SECURE = env.get_bool("ADMIN_COOKIE_SECURE", True)
SESSION_ENGINE = "django.contrib.sessions.backends.cache"
SESSION_COOKIE_NAME = "mt_admin_session"
SESSION_COOKIE_AGE = ADMIN_SESSION_HOURS * 3600
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_SECURE = ADMIN_COOKIE_SECURE
SESSION_SAVE_EVERY_REQUEST = False  # a fixed 8-hour session, not a sliding one

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

# --- Delivery queue: Celery on the same Redis ----------------------------------------------------
# "inline" runs deliveries inside the web process: for local tests without a worker only.
_queue_mode = env.get_choice("QUEUE_MODE", ("celery", "inline", "rq"), "celery")
QUEUE_MODE = "celery" if _queue_mode == "rq" else _queue_mode  # "rq" was the first hub's name
QUEUE_NAME = env.get_str("QUEUE_NAME", "otp-delivery")

# --- Security and rate limits (validity rules live in hub/rules.py) ------------------------------
RL_IP_SENDS_PER_HOUR = env.get_int("RL_IP_SENDS_PER_HOUR", 30, minimum=1)
RL_DESTINATION_SENDS_PER_HOUR = env.get_int("RL_DESTINATION_SENDS_PER_HOUR", 10, minimum=1)
RL_IP_VERIFIES_PER_HOUR = env.get_int("RL_IP_VERIFIES_PER_HOUR", 120, minimum=1)
RL_DEVICE_IP_PER_HOUR = env.get_int("RL_DEVICE_IP_PER_HOUR", 600, minimum=1)
RL_DEVICE_REGISTER_IP_PER_HOUR = env.get_int("RL_DEVICE_REGISTER_IP_PER_HOUR", 20, minimum=1)
RL_ADMIN_LOGIN_PER_HOUR = env.get_int("RL_ADMIN_LOGIN_PER_HOUR", 20, minimum=1)
LOCKOUT_SECONDS = env.get_int("LOCKOUT_SECONDS", 15 * 60, minimum=1)
PUSH_ACK_TIMEOUT_SECONDS = env.get_int("PUSH_ACK_TIMEOUT_SECONDS", 20, minimum=1)
ENROLLMENT_TTL_SECONDS = env.get_int("ENROLLMENT_TTL_SECONDS", 600, minimum=60)
DEVICE_SIGNATURE_MAX_SKEW_SECONDS = env.get_int("DEVICE_SIGNATURE_MAX_SKEW_SECONDS", 300, minimum=30)
MAX_DEVICES_PER_USER = env.get_int("MAX_DEVICES_PER_USER", 5, minimum=1)
DEFAULT_COUNTRY_CODE = env.get_str("DEFAULT_COUNTRY_CODE", "91")

# --- Email: real delivery through any SMTP provider (Gmail / Google Workspace, Amazon SES, ------
# SendGrid, Microsoft 365, Brevo, your own relay). Admin sign-in codes go this way. docs/email.md.
EMAIL_ENABLED = env.get_bool("EMAIL_ENABLED", True)
SMTP_HOST = env.get_str("SMTP_HOST")  # empty = email is not configured (the channel stays off)
SMTP_PORT = env.get_int("SMTP_PORT", 587, minimum=1)
SMTP_USERNAME = env.get_optional("SMTP_USERNAME")
SMTP_PASSWORD = env.get_optional("SMTP_PASSWORD")
SMTP_STARTTLS = env.get_bool("SMTP_STARTTLS", True)  # port 587
SMTP_SSL = env.get_bool("SMTP_SSL", False)  # implicit TLS, port 465
SMTP_TIMEOUT_SECONDS = env.get_float("SMTP_TIMEOUT_SECONDS", 15.0)
# Only for a relay inside your own network that accepts mail by IP address, without TLS or a login.
SMTP_ALLOW_INSECURE = env.get_bool("SMTP_ALLOW_INSECURE", False)
EMAIL_FROM = env.get_str("EMAIL_FROM", "MT OTP Hub <no-reply@manchestertech.example>")
EMAIL_REPLY_TO = env.get_optional("EMAIL_REPLY_TO")
EMAIL_CONFIGURED = EMAIL_ENABLED and bool(SMTP_HOST)

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = SMTP_HOST
EMAIL_PORT = SMTP_PORT
EMAIL_HOST_USER = SMTP_USERNAME or ""
EMAIL_HOST_PASSWORD = SMTP_PASSWORD or ""
EMAIL_USE_SSL = SMTP_SSL
EMAIL_USE_TLS = SMTP_STARTTLS and not SMTP_SSL
EMAIL_TIMEOUT = SMTP_TIMEOUT_SECONDS
DEFAULT_FROM_EMAIL = EMAIL_FROM
SERVER_EMAIL = EMAIL_FROM

# Hosts that only catch mail on a developer's machine; real recipients never get it.
_LOCAL_MAIL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "mailpit", "mailhog", "maildev", "smtp4dev"}


def email_config_problems(cfg: Any = None) -> list[str]:
    """Why the email settings can't deliver to real inboxes in production (empty = fine).

    `cfg` is django.conf.settings when called at run time; by default this module's values.
    """
    c = cfg if cfg is not None else sys.modules[__name__]
    if not c.EMAIL_ENABLED:
        return []
    problems: list[str] = []
    if not c.SMTP_HOST:
        problems.append("SMTP_HOST is empty (e.g. smtp.gmail.com, email-smtp.<region>.amazonaws.com, smtp.sendgrid.net)")
    elif c.SMTP_HOST.lower() in _LOCAL_MAIL_HOSTS:
        problems.append(f"SMTP_HOST={c.SMTP_HOST} is a local mail catcher, not a real mail provider")
    if bool(c.SMTP_USERNAME) != bool(c.SMTP_PASSWORD):
        problems.append("set both SMTP_USERNAME and SMTP_PASSWORD, or neither")
    if not c.SMTP_ALLOW_INSECURE:
        if not (c.SMTP_STARTTLS or c.SMTP_SSL):
            problems.append("SMTP_STARTTLS or SMTP_SSL must be true (codes and the password must not travel in clear text)")
        if not c.SMTP_USERNAME:
            problems.append("SMTP_USERNAME and SMTP_PASSWORD are empty (set SMTP_ALLOW_INSECURE=true only for an internal relay)")
    if c.SMTP_SSL and c.SMTP_PORT == 587:
        problems.append("SMTP_SSL=true is for port 465; on port 587 use SMTP_STARTTLS=true and SMTP_SSL=false")
    if not c.SMTP_SSL and c.SMTP_PORT == 465:
        problems.append("port 465 needs SMTP_SSL=true (or use port 587 with SMTP_STARTTLS=true)")
    _, from_addr = parseaddr(c.EMAIL_FROM)
    domain = from_addr.rpartition("@")[2].lower()
    if "@" not in from_addr or not domain or domain == "example.com" or domain.endswith((".example", ".test", ".invalid", ".local")):
        problems.append(f"EMAIL_FROM={c.EMAIL_FROM!r} needs a real sender address your provider has verified")
    return problems

# --- Push to the MT Authenticator: FCM (Android) and APNs (iOS); "log" prints instead -------------
PUSH_MODE = env.get_choice("PUSH_MODE", ("live", "log", "disabled"), "log")
FCM_PROJECT_ID = env.get_optional("FCM_PROJECT_ID")
FCM_SERVICE_ACCOUNT_FILE = env.get_optional("FCM_SERVICE_ACCOUNT_FILE")
FCM_SERVICE_ACCOUNT_JSON = env.get_optional("FCM_SERVICE_ACCOUNT_JSON")
APNS_KEY_ID = env.get_optional("APNS_KEY_ID")
APNS_TEAM_ID = env.get_optional("APNS_TEAM_ID")
APNS_BUNDLE_ID = env.get_optional("APNS_BUNDLE_ID")
APNS_PRIVATE_KEY_FILE = env.get_optional("APNS_PRIVATE_KEY_FILE")
APNS_PRIVATE_KEY = env.get_optional("APNS_PRIVATE_KEY")
APNS_USE_SANDBOX = env.get_bool("APNS_USE_SANDBOX", False)

# --- SMS (needs DLT registration in India) --------------------------------------------------------
SMS_PROVIDER = env.get_choice("SMS_PROVIDER", ("disabled", "msg91", "fast2sms", "twilio"), "disabled")
SMS_TEMPLATE = env.get_str(
    "SMS_TEMPLATE",
    "{code} is your {app} {purpose} code. It expires in {minutes} min. Do not share it. - Manchester Technologies",
)
MSG91_AUTH_KEY = env.get_optional("MSG91_AUTH_KEY")
MSG91_TEMPLATE_ID = env.get_optional("MSG91_TEMPLATE_ID")
MSG91_VAR_CODE = env.get_str("MSG91_VAR_CODE", "otp")
MSG91_VAR_APP = env.get_str("MSG91_VAR_APP", "app")
MSG91_VAR_MINUTES = env.get_str("MSG91_VAR_MINUTES", "minutes")
FAST2SMS_API_KEY = env.get_optional("FAST2SMS_API_KEY")
FAST2SMS_SENDER_ID = env.get_optional("FAST2SMS_SENDER_ID")
FAST2SMS_MESSAGE_ID = env.get_optional("FAST2SMS_MESSAGE_ID")
TWILIO_ACCOUNT_SID = env.get_optional("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = env.get_optional("TWILIO_AUTH_TOKEN")
TWILIO_FROM_NUMBER = env.get_optional("TWILIO_FROM_NUMBER")
TWILIO_MESSAGING_SERVICE_SID = env.get_optional("TWILIO_MESSAGING_SERVICE_SID")

# --- WhatsApp (Meta Cloud API, authentication template) -------------------------------------------
WHATSAPP_PROVIDER = env.get_choice("WHATSAPP_PROVIDER", ("disabled", "meta"), "disabled")
WHATSAPP_API_VERSION = env.get_str("WHATSAPP_API_VERSION", "v21.0")
WHATSAPP_TOKEN = env.get_optional("WHATSAPP_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = env.get_optional("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_TEMPLATE_NAME = env.get_optional("WHATSAPP_TEMPLATE_NAME")
WHATSAPP_TEMPLATE_LANGUAGE = env.get_str("WHATSAPP_TEMPLATE_LANGUAGE", "en")
WHATSAPP_COPY_CODE_BUTTON = env.get_bool("WHATSAPP_COPY_CODE_BUTTON", True)
WHATSAPP_APP_SECRET = env.get_optional("WHATSAPP_APP_SECRET")
WHATSAPP_VERIFY_TOKEN = env.get_optional("WHATSAPP_VERIFY_TOKEN")

# --- Alerts on unusual spikes ---------------------------------------------------------------------
ALERT_EMAILS = env.get_list("ALERT_EMAILS")
ALERT_WEBHOOK_URL = env.get_optional("ALERT_WEBHOOK_URL")
ALERT_CHECK_INTERVAL_SECONDS = env.get_int("ALERT_CHECK_INTERVAL_SECONDS", 60, minimum=10)
ALERT_WINDOW_MINUTES = env.get_int("ALERT_WINDOW_MINUTES", 5, minimum=1)
ALERT_BASELINE_HOURS = env.get_int("ALERT_BASELINE_HOURS", 24, minimum=1)
ALERT_MIN_SENDS = env.get_int("ALERT_MIN_SENDS", 50, minimum=1)
ALERT_SPIKE_FACTOR = env.get_float("ALERT_SPIKE_FACTOR", 3.0)
ALERT_MIN_FAILURES = env.get_int("ALERT_MIN_FAILURES", 10, minimum=1)
ALERT_FAILURE_RATE = env.get_float("ALERT_FAILURE_RATE", 0.25)
ALERT_LOCKOUT_THRESHOLD = env.get_int("ALERT_LOCKOUT_THRESHOLD", 20, minimum=1)
ALERT_COOLDOWN_MINUTES = env.get_int("ALERT_COOLDOWN_MINUTES", 30, minimum=1)

# --- Celery (delivery worker + periodic jobs) ------------------------------------------------------
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = None
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_DEFAULT_QUEUE = QUEUE_NAME
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = "UTC"
CELERY_TASK_TIME_LIMIT = 90
CELERY_TASK_SOFT_TIME_LIMIT = 60
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_POOL_LIMIT = env.get_int("CELERY_BROKER_POOL_LIMIT", 2, minimum=1)
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "visibility_timeout": 3600,
    "socket_timeout": 10,
    "socket_connect_timeout": 10,
    "health_check_interval": 30,
}
if REDIS_URL.startswith("rediss://") and "ssl_cert_reqs" not in REDIS_URL:
    # TLS to Redis (e.g. Redis Cloud with TLS on): verify the server's certificate.
    CELERY_BROKER_USE_SSL = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_WORKER_CANCEL_LONG_RUNNING_TASKS_ON_CONNECTION_LOSS = True
CELERY_BEAT_SCHEDULE = {
    # Spike alerts (sends, failures, lockouts), globally and per app.
    "check-alerts": {"task": "hub.check_alerts", "schedule": float(ALERT_CHECK_INTERVAL_SECONDS)},
    # Marks unused codes as expired in the logs once their time is up.
    "sweep-expired": {"task": "hub.sweep_expired", "schedule": 60.0},
}

# --- Django ---------------------------------------------------------------------------------------
INSTALLED_APPS = ["rest_framework", "drf_spectacular", "hub"]
MIDDLEWARE = [
    "hub.middleware.SecurityHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
]
ROOT_URLCONF = "otphub.urls"
WSGI_APPLICATION = "otphub.wsgi.application"
# Only the API reference page (/docs) uses templates.
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True, "OPTIONS": {}}]
APPEND_SLASH = False
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
USE_I18N = False
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024  # API bodies and provider webhooks are small JSON

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "DEFAULT_THROTTLE_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,
    "EXCEPTION_HANDLER": "hub.errors.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "MT OTP Hub",
    "VERSION": "2.0.0",
    "DESCRIPTION": (
        "One central service that creates, delivers and verifies one-time passwords for every "
        "Manchester Technologies app.\n\n"
        "* **Company apps** call `/v1/otp/*` with their `X-API-Key`.\n"
        "* **MT Authenticator** calls `/v1/devices/*`, signing every request with its device key.\n"
        "* **Providers** post delivery callbacks to `/v1/webhooks/{provider}`.\n"
        "* **The admin dashboard** uses `/admin/*` behind company login + 2FA."
    ),
    "SERVE_INCLUDE_SCHEMA": False,
    "DISABLE_ERRORS_AND_WARNINGS": True,
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "ApiKeyAuth": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
            "DeviceSignature": {
                "type": "apiKey", "in": "header", "name": "X-Signature",
                "description": "ECDSA P-256 signature over MT-OTP-DEVICE-V1 + method, path, X-Timestamp, "
                "X-Nonce, X-Device-Id and the body's SHA-256 (see the MT Authenticator).",
            },
            "AdminSession": {"type": "apiKey", "in": "cookie", "name": "mt_admin_session"},
        }
    },
}

# --- The admin dashboard (React + TypeScript), served from the same origin -----------------------
_default_dashboard = BASE_DIR / "dashboard_dist"
if not _default_dashboard.is_dir():
    _default_dashboard = BASE_DIR.parent / "dashboard" / "dist"  # local runs next to the repo
DASHBOARD_DIR = Path(env.get_str("DASHBOARD_DIR") or _default_dashboard)
STATIC_URL = "/static/"
STATIC_ROOT = None
WHITENOISE_ROOT = str(DASHBOARD_DIR) if DASHBOARD_DIR.is_dir() else None
WHITENOISE_INDEX_FILE = True
WHITENOISE_MAX_AGE = None  # index.html etc.: the middleware sends no-cache; /assets/ are immutable
WHITENOISE_ALLOW_ALL_ORIGINS = False


def _vite_hashed(path: str, url: str) -> bool:
    return url.startswith("/assets/")  # Vite puts a content hash in every file name there


WHITENOISE_IMMUTABLE_FILE_TEST = _vite_hashed

# --- Security headers ------------------------------------------------------------------------------
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # httpx logs every URL at INFO; APNs URLs contain device tokens.
        "httpx": {"level": "WARNING"},
        "httpcore": {"level": "WARNING"},
        "django.request": {"level": "ERROR"},
    },
}

# --- Production guard rails -----------------------------------------------------------------------
if IS_PRODUCTION and _COMMAND != "gen_secrets":
    _weak = _weak_secrets()
    if _weak:
        raise ImproperlyConfigured(
            "Production needs real secrets (32+ characters; ENCRYPTION_KEY = 32 bytes in base64) for: "
            + ", ".join(_weak)
            + ". Generate them with: python manage.py gen_secrets"
        )
    if QUEUE_MODE != "celery":
        raise ImproperlyConfigured("Production must use QUEUE_MODE=celery so slow providers don't block the API")
    if not DATABASE_URL:
        raise ImproperlyConfigured("Set DATABASE_URL to your Supabase connection string")
    _email_problems = email_config_problems()
    if _email_problems:
        raise ImproperlyConfigured(
            "Email can't reach real inboxes, and admin sign-in codes are sent by email: "
            + "; ".join(_email_problems)
            + ". See docs/email.md (or set EMAIL_ENABLED=false only if every admin signs in with push)."
        )
