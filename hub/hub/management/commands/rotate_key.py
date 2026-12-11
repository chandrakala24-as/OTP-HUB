"""Issue a new API key:  python manage.py rotate_key --slug erp --grace-minutes 60"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from ...models import ClientApp
from ...services import registry


class Command(BaseCommand):
    help = "Issue a new API key for an app. The old key can keep working for a grace period."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--slug", required=True)
        parser.add_argument("--grace-minutes", type=int, default=0, help="Keep the old key working this long")

    def handle(self, *args: Any, **options: Any) -> None:
        if not 0 <= options["grace_minutes"] <= 7 * 24 * 60:
            raise CommandError("--grace-minutes must be between 0 and 10080 (7 days)")
        app = ClientApp.objects.filter(slug=options["slug"]).first()
        if app is None or app.is_system:
            raise CommandError("No such app")
        key = registry.rotate_api_key(app, grace_minutes=options["grace_minutes"])
        self.stdout.write(self.style.SUCCESS(
            f"new API key for '{app.slug}' (old key valid for {options['grace_minutes']} more minutes):"
        ))
        self.stdout.write(key)
