"""Check everything the hub talks to:  python manage.py check_services

    Supabase (PostgreSQL)   reachable, encrypted, migrated, tables locked against the Data API
    Redis                   reachable, version 7.4, round-trip time
    Channels                which adapters are configured (push, email, SMS, WhatsApp)
    Celery worker           answers a ping (deliveries wait in the queue without one)

Prints hosts and versions, never passwords or keys.
"""

from __future__ import annotations

import smtplib
import time
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from ...channels import get_channels
from ...redisconn import get_redis
from ...signals import hub_tables


class Command(BaseCommand):
    help = "Check the connections to Supabase, Redis, the delivery channels and the Celery worker."
    requires_system_checks: list[str] = []

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--no-worker", action="store_true", help="Skip pinging the Celery worker")
        parser.add_argument("--smtp", action="store_true", help="Also connect and log in to the SMTP server (send one with: send_test_email you@company.com)")

    def _ok(self, text: str) -> None:
        self.stdout.write(self.style.SUCCESS("  OK    ") + text)

    def _warn(self, text: str) -> None:
        self.warnings += 1
        self.stdout.write(self.style.WARNING("  WARN  ") + text)

    def _fail(self, text: str) -> None:
        self.failures += 1
        self.stdout.write(self.style.ERROR("  FAIL  ") + text)

    def handle(self, *args: Any, **options: Any) -> None:
        self.failures = 0
        self.warnings = 0
        self.stdout.write(f"MT OTP Hub ({settings.ENVIRONMENT}) at {settings.PUBLIC_BASE_URL}")
        self._database()
        self._redis()
        self._channels(options["smtp"])
        if not options["no_worker"]:
            self._worker()
        summary = f"{self.failures} problem(s), {self.warnings} warning(s)"
        if self.failures:
            self.stdout.write(self.style.ERROR(summary))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS(summary))

    # --- Supabase (PostgreSQL) ---------------------------------------------------------------

    def _database(self) -> None:
        self.stdout.write("Database")
        if not settings.DATABASES.get("default"):
            self._fail("DATABASE_URL is not set (Supabase > Connect > Transaction pooler, port 6543)")
            return
        db = settings.DATABASES["default"]
        where = f"{db.get('USER')}@{db.get('HOST')}:{db.get('PORT')}/{db.get('NAME')}"
        try:
            started = time.perf_counter()
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_setting('server_version')")
                version = cursor.fetchone()[0]
            elapsed = (time.perf_counter() - started) * 1000
        except Exception as exc:  # noqa: BLE001
            self._fail(f"can't connect to {where}: {type(exc).__name__}: {str(exc).strip().splitlines()[0][:200]}")
            if str(db.get("HOST", "")).startswith("db.") and str(db.get("HOST", "")).endswith(".supabase.co"):
                self.stdout.write(
                    "        The direct host db.<project>.supabase.co is IPv6-only. From Render or Docker use the "
                    "Transaction pooler string (Supabase > Connect > Transaction pooler, port 6543)."
                )
            elif "max clients" in str(exc):
                self.stdout.write(
                    "        Supabase's Session pooler (port 5432) allows only a few clients (15 on small plans). "
                    "Use the Transaction pooler instead: the same URI with port 6543."
                )
            return
        self._ok(f"PostgreSQL {version} at {where} ({elapsed:.0f} ms incl. connecting)")
        if connection.vendor != "postgresql":
            self._warn(f"not PostgreSQL ({connection.vendor}): production must use Supabase")
            return
        pgconn = getattr(connection.connection, "pgconn", None)
        if pgconn is not None:
            if pgconn.ssl_in_use:
                self._ok("connection is encrypted (TLS)")
            else:
                self._warn("connection is not encrypted: add ?sslmode=require to DATABASE_URL")
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        if pending:
            self._fail(f"{len(pending)} migration(s) not applied: run python manage.py migrate")
            return
        self._ok("all migrations applied")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT relname, relrowsecurity FROM pg_class "
                "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' AND relname = ANY(%s)",
                [hub_tables()],
            )
            rls = dict(cursor.fetchall())
        open_tables = sorted(t for t in hub_tables() if t in rls and not rls[t])
        if open_tables:
            self._warn(
                "row level security is off for " + ", ".join(open_tables)
                + ": run python manage.py migrate again to lock them against Supabase's Data API"
            )
        else:
            self._ok("hub tables are closed to Supabase's Data API (row level security on, no policies)")

    # --- Redis -------------------------------------------------------------------------------

    def _redis(self) -> None:
        self.stdout.write("Redis")
        url = urlsplit(settings.REDIS_URL)
        where = f"{url.scheme}://{url.hostname}:{url.port or 6379}{url.path or ''}"
        try:
            r = get_redis()
            started = time.perf_counter()
            r.ping()
            elapsed = (time.perf_counter() - started) * 1000
            info = r.info("server")
        except Exception as exc:  # noqa: BLE001
            self._fail(f"can't reach {where}: {type(exc).__name__}: {str(exc)[:200]}")
            return
        version = str(info.get("redis_version", "?"))
        self._ok(f"Redis {version} at {where} (ping {elapsed:.1f} ms)")
        if not version.startswith("7.4"):
            self._warn(f"the hub is built and tested for Redis 7.4; this server runs {version}")
        if url.scheme == "redis" and url.hostname not in ("localhost", "127.0.0.1", "redis", None):
            self._warn("the connection to Redis is not encrypted: use rediss:// if your Redis provider offers TLS")

    # --- Channels ------------------------------------------------------------------------------

    def _channels(self, smtp: bool) -> None:
        self.stdout.write("Channels")
        adapters = get_channels().adapters
        for name in ("push", "email", "sms", "whatsapp"):
            adapter = adapters.get(name)
            if adapter is None:
                self._warn(f"{name}: not configured")
            else:
                self._ok(f"{name}: {adapter.provider}")
        self._ok("app: built in (company app inbox)")
        if settings.PUSH_MODE == "log":
            self._warn("PUSH_MODE=log: pushes are only written to the log (phones fetch codes when opened)")
        from otphub.settings import email_config_problems

        for problem in email_config_problems(settings):
            report = self._fail if settings.IS_PRODUCTION else self._warn
            report(f"email: {problem}")
        if smtp and "email" in adapters:
            from django.core.mail import get_connection

            try:
                with get_connection(fail_silently=False):
                    pass
                login = " and the login" if settings.EMAIL_HOST_USER else ""
                self._ok(f"SMTP {settings.EMAIL_HOST}:{settings.EMAIL_PORT} accepted the connection{login}")
            except smtplib.SMTPAuthenticationError:
                self._fail(
                    f"SMTP {settings.EMAIL_HOST}:{settings.EMAIL_PORT} refused the login for {settings.EMAIL_HOST_USER}: "
                    "check SMTP_USERNAME/SMTP_PASSWORD (Gmail and Microsoft 365 need an app password)"
                )
            except Exception as exc:  # noqa: BLE001
                self._fail(f"SMTP {settings.EMAIL_HOST}:{settings.EMAIL_PORT}: {type(exc).__name__}: {str(exc)[:200]}")

    # --- Celery worker -------------------------------------------------------------------------

    def _worker(self) -> None:
        self.stdout.write("Delivery worker")
        if settings.QUEUE_MODE == "inline":
            self._warn("QUEUE_MODE=inline: deliveries run inside the web process (development only)")
            return
        from otphub.celery import app

        try:
            replies = app.control.ping(timeout=3.0)
        except Exception as exc:  # noqa: BLE001
            self._fail(f"can't ask the queue: {type(exc).__name__}: {str(exc)[:200]}")
            return
        if replies:
            names = ", ".join(sorted(name for reply in replies for name in reply))
            self._ok(f"{len(replies)} worker(s) answered: {names}")
        else:
            self._warn("no Celery worker answered: codes are queued but nothing sends them. Start the worker.")
