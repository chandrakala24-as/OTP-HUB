"""Add or remove an app's channels and purposes:

    python manage.py update_app --slug erp --add-channels app --add-purposes gate_pass
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from ...errors import HubError
from ...models import ClientApp
from ...rules import CHANNELS, PURPOSES
from ...services import registry
from ._util import csv, hub_errors


def _changed(current: list[str], add: str | None, remove: str | None, allowed: tuple[str, ...], what: str) -> list[str]:
    result = list(current)
    for item in csv(add, allowed, what):
        if item not in result:
            result.append(item)
    drop = set(csv(remove, allowed, what))
    return [item for item in result if item not in drop]


class Command(BaseCommand):
    help = "Add or remove an app's channels and purposes."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--slug", required=True)
        parser.add_argument("--add-channels", help=f"Comma-separated, from: {','.join(CHANNELS)}")
        parser.add_argument("--remove-channels")
        parser.add_argument("--add-purposes", help=f"Comma-separated, from: {','.join(PURPOSES)}")
        parser.add_argument("--remove-purposes")

    def handle(self, *args: Any, **options: Any) -> None:
        app = ClientApp.objects.filter(slug=options["slug"]).first()
        if app is None or app.is_system:
            raise CommandError("No such app")
        channels = _changed(app.allowed_channels, options["add_channels"], options["remove_channels"], CHANNELS, "channels")
        purposes = _changed(app.allowed_purposes, options["add_purposes"], options["remove_purposes"], PURPOSES, "purposes")
        if not channels or not purposes:
            raise CommandError("An app needs at least one channel and one purpose")
        try:
            registry.update_app_fields(app, allowed_channels=channels, allowed_purposes=purposes)
        except HubError as exc:
            raise hub_errors(exc) from exc
        self.stdout.write(f"{app.slug}: channels={','.join(app.allowed_channels)} purposes={','.join(app.allowed_purposes)}")
