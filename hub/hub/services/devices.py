"""MT Authenticator devices: enrollment, registration, signed requests, pending codes and acks.

Each account on a phone (one app + one user) is its own device record with its own key pair.
Every device request is signed with that key; the private key never leaves the phone.
"""

from __future__ import annotations

import json
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..crypto import (
    DEVICE_KEY_ALG,
    DeviceKeyError,
    get_crypto,
    normalize_public_key,
    sha256_hex,
    signing_string,
    verify_device_signature,
)
from ..errors import HubError
from ..models import AppUser, ClientApp, Device, OtpRequest
from ..redisconn import get_redis
from . import totp, tracker
from .expiry import device_pending_index_key, device_pending_key
from .users import parse_destination, upsert_user


def _enroll_key(token: str) -> str:
    return f"enroll:{sha256_hex(token)}"


def create_enrollment(app: ClientApp, user_ref: str, destination: str | None) -> dict[str, Any]:
    """Called by a company app to show a QR code that links a user's phone."""
    if "push" not in app.allowed_channels and not app.totp_enabled:
        raise HubError(403, "channel_not_allowed", "This app uses neither push nor offline codes")
    dest = parse_destination(destination, settings.DEFAULT_COUNTRY_CODE) if destination else None
    user = upsert_user(get_crypto(), app.id, user_ref, dest)
    token = secrets.token_urlsafe(24)
    ttl = settings.ENROLLMENT_TTL_SECONDS
    get_redis().set(_enroll_key(token), json.dumps({"app_id": str(app.id), "user_id": str(user.id)}), ex=ttl)
    uri = "mtauth://enroll?" + urlencode({"hub": settings.PUBLIC_BASE_URL, "token": token, "app": app.name})
    return {"enrollment_token": token, "enrollment_uri": uri, "expires_in": ttl}


@dataclass
class SignedHeaders:
    device_id: str | None
    timestamp: str
    nonce: str
    signature: str


def signed_headers(meta: dict[str, Any]) -> SignedHeaders:
    """Read the X-Timestamp / X-Nonce / X-Signature (+ X-Device-Id) headers of a device request."""
    timestamp = meta.get("HTTP_X_TIMESTAMP")
    nonce = meta.get("HTTP_X_NONCE")
    signature = meta.get("HTTP_X_SIGNATURE")
    if not (timestamp and nonce and signature):
        raise HubError(401, "unsigned_request", "Device requests must be signed (X-Timestamp, X-Nonce, X-Signature)")
    return SignedHeaders(device_id=meta.get("HTTP_X_DEVICE_ID"), timestamp=timestamp, nonce=nonce, signature=signature)


def check_signature(*, public_key: str, method: str, path: str, body: bytes, headers: SignedHeaders) -> None:
    try:
        ts = int(headers.timestamp)
    except ValueError as exc:
        raise HubError(401, "bad_signature", "X-Timestamp must be unix seconds") from exc
    skew = settings.DEVICE_SIGNATURE_MAX_SKEW_SECONDS
    if abs(time.time() - ts) > skew:
        raise HubError(401, "stale_request", "Request timestamp is too far from server time")
    if not (8 <= len(headers.nonce) <= 64):
        raise HubError(401, "bad_signature", "X-Nonce must be 8-64 characters")
    message = signing_string(method, path, headers.timestamp, headers.nonce, headers.device_id, body)
    if not verify_device_signature(public_key, message, headers.signature):
        raise HubError(401, "bad_signature", "Device signature is not valid")
    # Replay protection: each nonce is accepted once within the allowed clock window.
    scope = headers.device_id or sha256_hex(public_key)[:32]
    if not get_redis().set(f"dnonce:{scope}:{headers.nonce}", 1, ex=2 * skew, nx=True):
        raise HubError(401, "replayed_request", "This request was already used")


def authenticate_device(*, method: str, path: str, body: bytes, headers: SignedHeaders) -> Device:
    if not headers.device_id:
        raise HubError(401, "unauthorized", "X-Device-Id is required")
    try:
        device_uuid = uuid.UUID(headers.device_id)
    except ValueError as exc:
        raise HubError(401, "unauthorized", "Unknown device") from exc
    device = Device.objects.filter(pk=device_uuid).first()
    if device is None or device.status != "active":
        raise HubError(401, "unauthorized", "Unknown or removed device")
    check_signature(public_key=device.public_key, method=method, path=path, body=body, headers=headers)
    device.last_seen_at = timezone.now()
    Device.objects.filter(pk=device.pk).update(last_seen_at=device.last_seen_at)
    return device


def register_device(
    *,
    enrollment_token: str,
    platform: str,
    push_provider: str,
    push_token: str | None,
    public_key: str,
    device_name: str | None,
    method: str,
    path: str,
    body: bytes,
    headers: SignedHeaders,
) -> dict[str, Any]:
    try:
        public_key = normalize_public_key(public_key)
    except DeviceKeyError as exc:
        raise HubError(422, "invalid_public_key", str(exc)) from exc
    # Proof of possession: the registration itself is signed with the new private key.
    check_signature(public_key=public_key, method=method, path=path, body=body, headers=headers)

    raw = get_redis().getdel(_enroll_key(enrollment_token))
    if not raw:
        raise HubError(400, "invalid_enrollment", "The enrollment code is invalid or has expired")
    enrollment = json.loads(raw)

    with transaction.atomic():
        app = ClientApp.objects.filter(pk=enrollment["app_id"]).first()
        # Lock the user row so two phones registering at once can't pass the device limit together.
        user = AppUser.objects.select_for_update().filter(pk=enrollment["user_id"]).first()
        if app is None or user is None or app.status != "active":
            raise HubError(400, "invalid_enrollment", "The enrollment code is no longer valid")
        count = Device.objects.filter(user_id=user.id, status="active").count()
        if count >= settings.MAX_DEVICES_PER_USER:
            raise HubError(409, "too_many_devices", "Remove an old phone before adding another one")
        device = Device(
            id=uuid.uuid4(),
            user=user,
            platform=platform,
            push_provider=push_provider if push_token else "none",
            push_token=push_token,
            public_key=public_key,
            key_algorithm=DEVICE_KEY_ALG,
            name=device_name,
            last_seen_at=timezone.now(),
        )
        sealed_totp = totp.provision(device) if app.totp_enabled else None
        device.save(force_insert=True)
    return {
        "device_id": str(device.id),
        "app": {"id": str(app.id), "name": app.name},
        "user_ref": user.user_ref,
        "totp": sealed_totp,
    }


def update_device(device: Device, *, push_token: str | None, push_provider: str | None, name: str | None) -> None:
    row = Device.objects.filter(pk=device.pk).first()
    if row is None:
        raise HubError(404, "not_found", "Unknown device")
    fields: list[str] = []
    if push_token is not None:
        row.push_token = push_token or None
        row.push_provider = (push_provider or row.push_provider) if push_token else "none"
        fields += ["push_token", "push_provider"]
    if name is not None:
        row.name = name
        fields.append("name")
    if fields:
        row.save(update_fields=fields)


def pending_codes(device: Device) -> list[dict[str, Any]]:
    r = get_redis()
    index = device_pending_index_key(str(device.id))
    request_ids = sorted(r.smembers(index))
    if not request_ids:
        return []
    values = r.mget([device_pending_key(str(device.id), rid) for rid in request_ids])
    items, gone = [], []
    for rid, value in zip(request_ids, values):
        if value is None:
            gone.append(rid)
        else:
            items.append(json.loads(value))
    if gone:
        r.srem(index, *gone)
    now = int(time.time())
    return sorted((i for i in items if i["expires_at"] > now), key=lambda i: i["expires_at"], reverse=True)


def acknowledge(device: Device, request_id: str) -> None:
    if not get_redis().exists(device_pending_key(str(device.id), request_id)):
        # Already used or expired: accept a late ack only for this device's own request.
        req = OtpRequest.objects.filter(pk=request_id).only("user_id").first()
        if req is None or req.user_id != device.user_id:
            raise HubError(404, "not_found", "No such code for this device")
    tracker.mark_delivered(request_id, "push", detail={"device_id": str(device.id)})


def revoke_device(device_id: uuid.UUID | str) -> bool:
    with transaction.atomic():
        device = Device.objects.select_for_update().filter(pk=device_id).first()
        if device is None or device.status == "revoked":
            return False
        device.status = "revoked"
        device.revoked_at = timezone.now()
        device.push_token = None
        device.totp_secret_enc = None
        device.save(update_fields=["status", "revoked_at", "push_token", "totp_secret_enc"])
    r = get_redis()
    index = device_pending_index_key(str(device_id))
    request_ids = r.smembers(index)
    r.delete(index, *[device_pending_key(str(device_id), rid) for rid in request_ids])
    return True
