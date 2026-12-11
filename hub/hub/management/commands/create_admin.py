"""Create a dashboard admin:  python manage.py create_admin --email you@company.com --name "Your Name" """

from __future__ import annotations

import getpass
import sys
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from ...errors import HubError
from ...models import AdminUser
from ...services import registry
from ...services.admin_auth import hash_password
from ...services.users import parse_destination


class Command(BaseCommand):
    help = "Create a person who can sign in to the admin dashboard (password + a code from the hub)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", required=True)
        parser.add_argument("--role", choices=["admin", "viewer"], default="admin")
        parser.add_argument("--password-stdin", action="store_true", help="Read the password from stdin")

    def handle(self, *args: Any, **options: Any) -> None:
        # The sign-in code goes to this address, so it must be one the hub can email.
        try:
            destination = parse_destination(options["email"], settings.DEFAULT_COUNTRY_CODE)
        except HubError as exc:
            raise CommandError(f"{exc.message}: the hub emails each sign-in code to this address") from None
        if destination.kind != "email":
            raise CommandError("--email must be an email address")
        email = destination.value
        if AdminUser.objects.filter(email=email).exists():
            raise CommandError("An admin with this email already exists")
        if options["password_stdin"]:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = getpass.getpass("Password: ")
            if getpass.getpass("Password again: ") != password:
                raise CommandError("The passwords don't match")
        if len(password) < 12:
            raise CommandError("Password must be at least 12 characters")
        AdminUser.objects.create(email=email, name=options["name"], password_hash=hash_password(password), role=options["role"])
        registry.ensure_admin_app()
        self.stdout.write(self.style.SUCCESS(f"admin {email} created ({options['role']})"))
