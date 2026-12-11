"""Register a company app and print its API key:

    python manage.py create_app --name ERP --slug erp --channels push,email --purposes login,password_reset
    python manage.py create_app --name "Demo ERP" --slug demo-erp --channels app --purposes gate_pass \\
        --key-from-env DEMO_ERP_API_KEY      # keep the key the app already has
"""

from __future__ import annotations

import os
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from ...errors import HubError
from ...rules import CHANNELS, PURPOSES
from ...services import registry
from ._util import csv, hub_errors


class Command(BaseCommand):
    help = "Register a company app. Prints its API key once (only a hash is stored)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--name", required=True)
        parser.add_argument("--slug", required=True)
        parser.add_argument("--channels", default="push,email", help=f"Comma-separated, from: {','.join(CHANNELS)}")
        parser.add_argument("--purposes", default=",".join(PURPOSES), help=f"Comma-separated, from: {','.join(PURPOSES)}")
        parser.add_argument("--totp", action="store_true", help="Allow offline TOTP codes from the MT Authenticator")
        parser.add_argument("--rate-limit", type=int, default=1000, help="Max sends per hour for the whole app")
        parser.add_argument(
            "--key-from-env",
            metavar="NAME",
            help="Register the app with the API key it already has, read from this environment variable "
            "(or .env). The key is not printed.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        existing = None
        if options["key_from_env"]:
            existing = os.environ.get(options["key_from_env"], "").strip()
            if not existing:
                raise CommandError(f"{options['key_from_env']} is not set in the environment or .env")
        try:
            app, key = registry.create_app(
                name=options["name"],
                slug=options["slug"],
                allowed_channels=csv(options["channels"], CHANNELS, "channels"),
                allowed_purposes=csv(options["purposes"], PURPOSES, "purposes"),
                totp_enabled=options["totp"],
                rate_limit_per_hour=options["rate_limit"],
                existing_key=existing,
            )
        except HubError as exc:
            raise hub_errors(exc) from exc
        if existing:
            self.stdout.write(self.style.SUCCESS(
                f"app '{app.name}' created with the key from {options['key_from_env']} ({app.api_key_prefix}...)"
            ))
        else:
            self.stdout.write(self.style.SUCCESS(f"app '{app.name}' created. API key (shown once, store it in the app's secrets):"))
            self.stdout.write(key)
