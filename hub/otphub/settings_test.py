"""Settings for the automated tests: no .env, no real providers, a throwaway database.

The tests use fakeredis for the hub's own keys and fake channel adapters, so nothing is sent.
The database is SQLite in memory unless TEST_DATABASE_URL points at a PostgreSQL server; never
point it at the production Supabase database (the test runner creates and drops a database).
"""

from __future__ import annotations

import os

os.environ["OTPHUB_DOTENV"] = "off"  # ignore the developer's .env (it may hold Supabase credentials)
os.environ["ENVIRONMENT"] = "test"
os.environ.pop("DATABASE_URL", None)
os.environ["SMTP_HOST"] = "smtp.hub.test"  # the email channel is on; pytest-django swaps in its outbox

from .settings import *  # noqa: E402,F403
from .settings import database_settings  # noqa: E402

_test_db = os.environ.get("TEST_DATABASE_URL", "").strip()
DATABASES = (
    {"default": database_settings(_test_db)}
    if _test_db
    else {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
)

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast tests only
QUEUE_MODE = "inline"
PUSH_MODE = "log"
ADMIN_COOKIE_SECURE = False
SESSION_COOKIE_SECURE = False
PUBLIC_BASE_URL = "http://hub.test"
ALLOWED_HOSTS = ["testserver", "hub.test", "localhost"]
WEBHOOK_SECRET = "test-webhook-secret"
TWILIO_AUTH_TOKEN = "twilio-token"
WHATSAPP_APP_SECRET = "wa-secret"
WHATSAPP_VERIFY_TOKEN = "wa-verify"
TRUSTED_PROXY_COUNT = 0
CLIENT_IP_HEADER = ""
