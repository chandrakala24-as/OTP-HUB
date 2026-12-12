"""Send one real email through the configured SMTP provider:

    python manage.py send_test_email you@company.com

Use it after setting SMTP_* and EMAIL_FROM, before relying on emailed admin sign-in codes. It
contains no code and prints the server, port and sender, never the password.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from ...channels.base import DeliveryError
from ...channels.email import SmtpEmailAdapter
from ...errors import HubError
from ...services.users import parse_destination


class Command(BaseCommand):
    help = "Send a test email through the SMTP settings (SMTP_HOST, SMTP_USERNAME, EMAIL_FROM, ...)."
    requires_system_checks: list[str] = []

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("to", help="Address to send the test email to")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            destination = parse_destination(options["to"], settings.DEFAULT_COUNTRY_CODE)
        except HubError as exc:
            raise CommandError(exc.message) from None
        if destination.kind != "email":
            raise CommandError("Give an email address")
        if not settings.EMAIL_ENABLED:
            raise CommandError("EMAIL_ENABLED=false: email is turned off")
        if not settings.SMTP_HOST:
            raise CommandError("SMTP_HOST is empty: set the SMTP settings first (docs/email.md)")
        security = "SSL/TLS" if settings.EMAIL_USE_SSL else "STARTTLS" if settings.EMAIL_USE_TLS else "no encryption"
        login = settings.EMAIL_HOST_USER or "no login"
        self.stdout.write(f"Sending through {settings.EMAIL_HOST}:{settings.EMAIL_PORT} ({security}, {login}) as {settings.EMAIL_FROM}")
        from otphub.settings import email_config_problems

        for problem in email_config_problems(settings):
            self.stdout.write(self.style.WARNING(f"  production would refuse this: {problem}"))
        try:
            SmtpEmailAdapter().send_notice(
                destination.value,
                "MT OTP Hub test email",
                "This is a test from the MT OTP Hub. Email delivery works: admin sign-in codes will arrive like this.",
            )
        except DeliveryError as exc:
            raise CommandError(f"Not sent: {exc.reason}") from None
        self.stdout.write(self.style.SUCCESS(f"Sent to {destination.value}. Check the inbox (and the spam folder)."))
