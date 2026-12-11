"""Start-up checks (python manage.py check, runserver, migrate) with plain-language fixes."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.checks import Error, Warning, register


@register()
def hub_configuration(app_configs: Any = None, **kwargs: Any) -> list:
    problems: list = []
    if settings.ENVIRONMENT != "test" and not settings.DATABASE_URL:
        problems.append(
            Error(
                "DATABASE_URL is not set.",
                hint="Put your Supabase connection string in .env (Supabase > Connect > Transaction pooler, port 6543), "
                "with your database password in place of [YOUR-PASSWORD].",
                id="hub.E001",
            )
        )
    if "[YOUR-" in settings.DATABASE_URL:
        problems.append(
            Error(
                "DATABASE_URL still contains a placeholder such as [YOUR-PASSWORD].",
                hint="Replace it with your Supabase database password "
                "(Supabase > Project Settings > Database > Reset database password if you don't have it).",
                id="hub.E002",
            )
        )
    if "[YOUR-" in settings.REDIS_URL:
        problems.append(
            Error(
                "REDIS_URL still contains a placeholder.",
                hint="Use redis://default:<password>@<public endpoint> from your Redis Cloud database page.",
                id="hub.E003",
            )
        )
    if settings.ENVIRONMENT == "production" and not settings.ADMIN_COOKIE_SECURE:
        problems.append(
            Warning(
                "ADMIN_COOKIE_SECURE is off in production.",
                hint="Serve the hub over HTTPS and set ADMIN_COOKIE_SECURE=true.",
                id="hub.W001",
            )
        )
    return problems
