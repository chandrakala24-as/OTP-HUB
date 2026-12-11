"""Users of client apps. Phone and email are stored as a keyed lookup hash + encrypted value."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

import phonenumbers
from django.db import IntegrityError, transaction
from email_validator import EmailNotValidError, validate_email

from ..crypto import Crypto
from ..errors import HubError
from ..models import AppUser, Device


@dataclass(frozen=True)
class Destination:
    kind: Literal["email", "phone"]
    value: str  # normalized: lowercase email or E.164 phone


def parse_destination(raw: str, default_country_code: str) -> Destination:
    raw = raw.strip()
    if "@" in raw:
        try:
            result = validate_email(raw, check_deliverability=False)
        except EmailNotValidError as exc:
            raise HubError(422, "invalid_destination", "destination is not a valid email address") from exc
        return Destination("email", result.normalized.lower())
    try:
        if raw.startswith("+"):
            number = phonenumbers.parse(raw, None)
        else:
            region = phonenumbers.region_code_for_country_code(int(default_country_code))
            number = phonenumbers.parse(raw, region)
    except (phonenumbers.NumberParseException, ValueError) as exc:
        raise HubError(422, "invalid_destination", "destination must be an email address or phone number") from exc
    if not phonenumbers.is_valid_number(number):
        raise HubError(422, "invalid_destination", "destination is not a valid phone number")
    return Destination("phone", phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164))


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    return f"{local[0]}{'*' * max(len(local) - 1, 2)}@{domain}"


def mask_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    return f"{phone[:3]}{'*' * max(len(phone) - 7, 2)}{phone[-4:]}"


@dataclass
class Contacts:
    email: str | None
    phone: str | None


def user_contacts(crypto: Crypto, user: AppUser) -> Contacts:
    ctx = f"user:{user.id}"
    return Contacts(
        email=crypto.decrypt(user.email_enc, context=ctx + ":email") if user.email_enc else None,
        phone=crypto.decrypt(user.phone_enc, context=ctx + ":phone") if user.phone_enc else None,
    )


def find_user(app_id: uuid.UUID, user_ref: str) -> AppUser | None:
    return AppUser.objects.filter(app_id=app_id, user_ref=user_ref).first()


def _apply_destination(crypto: Crypto, user: AppUser, destination: Destination | None) -> list[str]:
    """Store a new email or phone on the user; returns the changed fields."""
    if destination is None:
        return []
    lookup = crypto.lookup_hash(destination.kind, destination.value)
    ctx = f"user:{user.id}:{destination.kind}"
    if destination.kind == "email" and user.email_hash != lookup:
        user.email_hash = lookup
        user.email_enc = crypto.encrypt(destination.value, context=ctx)
        return ["email_hash", "email_enc"]
    if destination.kind == "phone" and user.phone_hash != lookup:
        user.phone_hash = lookup
        user.phone_enc = crypto.encrypt(destination.value, context=ctx)
        return ["phone_hash", "phone_enc"]
    return []


def upsert_user(crypto: Crypto, app_id: uuid.UUID, user_ref: str, destination: Destination | None) -> AppUser:
    user = find_user(app_id, user_ref)
    if user is None:
        user = AppUser(id=uuid.uuid4(), app_id=app_id, user_ref=user_ref)
        _apply_destination(crypto, user, destination)
        try:
            with transaction.atomic():
                user.save(force_insert=True)
            return user
        except IntegrityError:
            # The same user's first two requests arrived together: the other one created it.
            user = AppUser.objects.get(app_id=app_id, user_ref=user_ref)
    changed = _apply_destination(crypto, user, destination)
    if changed:
        user.save(update_fields=[*changed, "updated_at"])
    return user


def active_devices(user_id: uuid.UUID) -> list[Device]:
    return list(Device.objects.filter(user_id=user_id, status="active").order_by("created_at"))
