"""Client Registry: which apps may use the hub, with which channels, purposes and rules."""

from __future__ import annotations

import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from ..crypto import NewApiKey, generate_api_key, hash_api_key
from ..errors import HubError
from ..models import ClientApp
from ..rules import CHANNELS, DEFAULT_RULES, PURPOSES, ValidityRule, tightening_violations

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$")
API_KEY_RE = re.compile(r"^(mtk_[0-9a-f]{8})_[A-Za-z0-9_-]{32,}$")


def authenticate_api_key(api_key: str) -> ClientApp | None:
    key_hash = hash_api_key(api_key)
    app = ClientApp.objects.filter(Q(api_key_hash=key_hash) | Q(previous_api_key_hash=key_hash)).first()
    if app is None:
        return None
    if app.api_key_hash != key_hash:  # matched the previous key: only valid during the grace period
        if not app.previous_api_key_expires_at or app.previous_api_key_expires_at <= timezone.now():
            return None
    return app


def effective_rule(app: ClientApp, purpose: str) -> ValidityRule:
    custom = (app.custom_rules or {}).get(purpose)
    if custom:
        return ValidityRule(
            int(custom["ttl_seconds"]),
            int(custom["max_attempts"]),
            int(custom["resend_wait_seconds"]),
            int(custom["max_per_hour"]),
        )
    return DEFAULT_RULES[purpose]


def validate_app_fields(channels: list[str] | None, purposes: list[str] | None) -> None:
    if channels is not None:
        unknown = sorted(set(channels) - set(CHANNELS))
        if unknown:
            raise HubError(422, "invalid_channels", f"Unknown channels: {', '.join(unknown)}")
    if purposes is not None:
        unknown = sorted(set(purposes) - set(PURPOSES))
        if unknown:
            raise HubError(422, "invalid_purposes", f"Unknown purposes: {', '.join(unknown)}")
        if not purposes:
            raise HubError(422, "invalid_purposes", "An app needs at least one purpose")


def _ordered(values: list[str], order: tuple[str, ...]) -> list[str]:
    wanted = set(values)
    return [v for v in order if v in wanted]


def create_app(
    *,
    name: str,
    slug: str,
    allowed_channels: list[str],
    allowed_purposes: list[str],
    totp_enabled: bool = False,
    rate_limit_per_hour: int = 1000,
    is_system: bool = False,
    existing_key: str | None = None,
) -> tuple[ClientApp, str]:
    """Create an app and return it with its API key (shown once, stored only as a hash).

    existing_key: register the app with a key it already has (moving an app from another hub),
    instead of issuing a new one.
    """
    if not SLUG_RE.match(slug):
        raise HubError(422, "invalid_slug", "Slug must be 3-50 lowercase letters, digits or dashes")
    validate_app_fields(allowed_channels, allowed_purposes)
    if ClientApp.objects.filter(Q(slug=slug) | Q(name=name)).exists():
        raise HubError(409, "app_exists", "An app with this name or slug already exists")
    if existing_key is not None:
        existing_key = existing_key.strip()
        match = API_KEY_RE.match(existing_key)
        if not match:
            raise HubError(422, "invalid_api_key", "The existing key doesn't look like a hub API key (mtk_...)")
        if ClientApp.objects.filter(api_key_hash=hash_api_key(existing_key)).exists():
            raise HubError(409, "app_exists", "Another app already uses this API key")
        key = NewApiKey(plaintext=existing_key, prefix=match.group(1), hash=hash_api_key(existing_key))
    else:
        key = generate_api_key()
    app = ClientApp(
        name=name,
        slug=slug,
        api_key_hash=key.hash,
        api_key_prefix=key.prefix,
        allowed_channels=_ordered(allowed_channels, CHANNELS),
        allowed_purposes=_ordered(allowed_purposes, PURPOSES),
        custom_rules={},
        totp_enabled=totp_enabled,
        rate_limit_per_hour=rate_limit_per_hour,
        is_system=is_system,
    )
    try:
        with transaction.atomic():
            app.save(force_insert=True)
    except IntegrityError as exc:  # created at the same moment by someone else
        raise HubError(409, "app_exists", "An app with this name or slug already exists") from exc
    return app, key.plaintext


def update_app_fields(
    app: ClientApp,
    *,
    name: str | None = None,
    allowed_channels: list[str] | None = None,
    allowed_purposes: list[str] | None = None,
    totp_enabled: bool | None = None,
    rate_limit_per_hour: int | None = None,
    status: str | None = None,
) -> None:
    """Change an app's settings and save them."""
    validate_app_fields(allowed_channels, allowed_purposes)
    if app.is_system and status == "suspended":
        raise HubError(409, "system_app", "The hub's own admin app can't be suspended")
    if name is not None and name != app.name:
        if ClientApp.objects.filter(name=name).exclude(pk=app.pk).exists():
            raise HubError(409, "app_exists", "An app with this name already exists")
        app.name = name
    if allowed_channels is not None:
        app.allowed_channels = _ordered(allowed_channels, CHANNELS)
    if allowed_purposes is not None:
        app.allowed_purposes = _ordered(allowed_purposes, PURPOSES)
    if totp_enabled is not None:
        app.totp_enabled = totp_enabled
    if rate_limit_per_hour is not None:
        app.rate_limit_per_hour = rate_limit_per_hour
    if status is not None:
        app.status = status
    try:
        with transaction.atomic():
            app.save()
    except IntegrityError as exc:
        raise HubError(409, "app_exists", "An app with this name already exists") from exc


def rotate_api_key(app: ClientApp, *, grace_minutes: int = 0) -> str:
    """Issue a new key and save it. The old one keeps working for `grace_minutes` (0 = revoked now)."""
    key = generate_api_key()
    if grace_minutes > 0:
        app.previous_api_key_hash = app.api_key_hash
        app.previous_api_key_expires_at = timezone.now() + timedelta(minutes=grace_minutes)
    else:
        app.previous_api_key_hash = None
        app.previous_api_key_expires_at = None
    app.api_key_hash = key.hash
    app.api_key_prefix = key.prefix
    app.save(
        update_fields=[
            "api_key_hash", "api_key_prefix", "previous_api_key_hash", "previous_api_key_expires_at", "updated_at"
        ]
    )
    return key.plaintext


def set_rule(app: ClientApp, purpose: str, rule: ValidityRule) -> None:
    if purpose not in PURPOSES:
        raise HubError(404, "unknown_purpose", "Unknown purpose")
    problems = tightening_violations(purpose, rule)
    if problems:
        raise HubError(422, "rule_not_tighter", "Rules can only be tightened: " + "; ".join(problems))
    app.custom_rules = {**(app.custom_rules or {}), purpose: rule.as_dict()}
    app.save(update_fields=["custom_rules", "updated_at"])


def reset_rule(app: ClientApp, purpose: str) -> None:
    rules = dict(app.custom_rules or {})
    if rules.pop(purpose, None) is not None:
        app.custom_rules = rules
        app.save(update_fields=["custom_rules", "updated_at"])


def ensure_admin_app() -> ClientApp:
    """The dashboard's own 2FA runs through the hub, as a system client app."""
    app = ClientApp.objects.filter(slug=settings.ADMIN_APP_SLUG).first()
    if app is not None:
        return app
    try:
        app, _ = create_app(
            name="MT OTP Hub Admin",
            slug=settings.ADMIN_APP_SLUG,
            allowed_channels=["push", "email"],
            allowed_purposes=["login"],
            totp_enabled=True,
            rate_limit_per_hour=500,
            is_system=True,
        )
    except HubError:
        # Another process created it at the same moment.
        return ClientApp.objects.get(slug=settings.ADMIN_APP_SLUG)
    # The system app is used in-process only; make its API key unusable.
    app.api_key_hash = hash_api_key("disabled:" + secrets.token_hex(32))
    app.api_key_prefix = "internal"
    app.save(update_fields=["api_key_hash", "api_key_prefix", "updated_at"])
    return app
