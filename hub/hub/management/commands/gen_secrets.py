"""Print fresh secrets for .env / Render:  python manage.py gen_secrets"""

from __future__ import annotations

import base64
import os
import secrets
from typing import Any

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Print fresh values for the five secrets (OTP_PEPPER, ENCRYPTION_KEY, LOOKUP_KEY, SESSION_SECRET, WEBHOOK_SECRET)."
    requires_system_checks: list[str] = []

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(f"OTP_PEPPER={secrets.token_urlsafe(48)}")
        self.stdout.write(f"ENCRYPTION_KEY={base64.b64encode(os.urandom(32)).decode()}")
        self.stdout.write(f"LOOKUP_KEY={secrets.token_urlsafe(48)}")
        self.stdout.write(f"SESSION_SECRET={secrets.token_urlsafe(48)}")
        self.stdout.write(f"WEBHOOK_SECRET={secrets.token_urlsafe(32)}")
        self.stderr.write(
            "Keep these safe and use the same values everywhere the hub runs against the same database: "
            "losing ENCRYPTION_KEY makes stored phone numbers, emails and TOTP secrets unreadable."
        )
