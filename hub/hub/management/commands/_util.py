"""Shared helpers for the hub's operator commands."""

from __future__ import annotations

from django.core.management.base import CommandError

from ...errors import HubError


def csv(value: str | None, allowed: tuple[str, ...], what: str) -> list[str]:
    items = [v.strip() for v in (value or "").split(",") if v.strip()]
    bad = [v for v in items if v not in allowed]
    if bad:
        raise CommandError(f"Unknown {what}: {', '.join(bad)} (allowed: {', '.join(allowed)})")
    return items


def hub_errors(error: HubError) -> CommandError:
    return CommandError(f"{error.message} ({error.code})")
