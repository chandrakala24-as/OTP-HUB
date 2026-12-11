"""List registered apps:  python manage.py list_apps"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from ...models import ClientApp


class Command(BaseCommand):
    help = "List the registered company apps (never their keys)."

    def handle(self, *args: Any, **options: Any) -> None:
        apps = ClientApp.objects.order_by("is_system", "name")
        if not apps:
            self.stdout.write("no apps yet: python manage.py create_app --help")
        for app in apps:
            self.stdout.write(
                f"{app.slug:20} {app.status:10} {app.api_key_prefix:14} channels={','.join(app.allowed_channels)} "
                f"purposes={','.join(app.allowed_purposes)} totp={app.totp_enabled}{' (system)' if app.is_system else ''}"
            )
