"""Admin dashboard API: sign-in with 2FA through the hub, apps and keys, rules, logs, stats."""

from __future__ import annotations

import json
import secrets
import uuid
from typing import Any

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from ..channels import get_channels
from ..crypto import get_crypto, sha256_hex
from ..errors import HubError
from ..models import ACTIVE_STATUSES, AdminUser, Alert, ClientApp, Device, OtpEvent, OtpRequest
from ..redisconn import get_redis
from ..rules import CHANNELS, DEFAULT_RULES, PURPOSE_LABELS, PURPOSES, ValidityRule
from ..services import admin_auth, registry, stats
from ..services.devices import create_enrollment, revoke_device
from ..services.expiry import OtpKeys
from ..services.otp import effective_status, event_view, record_verify_outcome, send_otp, verify_otp
from ..services.ratelimit import hit
from ..services.users import mask_email, mask_phone, user_contacts
from .common import (
    ADMIN_SESSION,
    caller_ip,
    doc,
    no_content,
    parse_body,
    parse_query,
    path_int,
    path_uuid,
    require_admin,
    require_admin_writer,
)
from .serializers import (
    AdminLoginSerializer,
    AdminResendSerializer,
    AdminVerifySerializer,
    AlertsQuerySerializer,
    AppCreateSerializer,
    AppUpdateSerializer,
    DevicesQuerySerializer,
    RequestsQuerySerializer,
    RotateKeySerializer,
    RuleSerializer,
    StatsQuerySerializer,
    UnlockSerializer,
)

TAG = "Admin dashboard"
CHALLENGE_TTL = 600


def _challenge_key(challenge: str) -> str:
    return f"admin2fa:{sha256_hex(challenge)}"


def _admin_out(admin: AdminUser) -> dict[str, Any]:
    return {
        "id": str(admin.id),
        "email": admin.email,
        "name": admin.name,
        "role": admin.role,
        "last_login_at": admin.last_login_at,
    }


# --- Sign-in --------------------------------------------------------------------------------

@doc(TAG, summary="Sign in, step 1: email + password (sends a code)", request=AdminLoginSerializer, auth=[])
@api_view(["POST"])
def login(request: Request) -> Response:
    body = parse_body(AdminLoginSerializer, request)
    ip = caller_ip(request)
    email = body["email"].strip().lower()
    r = get_redis()
    for key in (f"rl:alogin:ip:{ip}", f"rl:alogin:email:{sha256_hex(email)}"):
        result = hit(r, key, settings.RL_ADMIN_LOGIN_PER_HOUR)
        if not result.allowed:
            raise HubError(429, "rate_limited", "Too many sign-in attempts. Try again later.", retry_after=result.retry_after)

    admin = AdminUser.objects.filter(email=email).first()
    ok = admin_auth.verify_password(admin.password_hash if admin else None, body["password"])
    if admin is None or not ok or admin.status != "active":
        raise HubError(401, "invalid_credentials", "Email or password is wrong")

    # Second factor: a code sent by the hub itself (push to the MT Authenticator, else email).
    app = registry.ensure_admin_app()
    result = send_otp(
        app, user_ref=admin_auth.admin_user_ref(admin), destination=admin.email,
        purpose="login", channel=None, ip=ip, client_ip=ip,
    )
    challenge = secrets.token_urlsafe(24)
    r.set(_challenge_key(challenge), json.dumps({"admin_id": str(admin.id), "request_id": result.request_id}), ex=CHALLENGE_TTL)
    return Response({
        "challenge": challenge,
        "channel_used": result.channel_used,
        "expires_in": result.expires_in,
        "resend_after": result.resend_after,
        "totp_available": _admin_has_totp(app, admin),
    })


def _admin_has_totp(app: ClientApp, admin: AdminUser) -> bool:
    return Device.objects.filter(
        user__app_id=app.id,
        user__user_ref=admin_auth.admin_user_ref(admin),
        status="active",
        totp_secret_enc__isnull=False,
    ).exists()


def _load_challenge(challenge: str) -> dict[str, str]:
    raw = get_redis().get(_challenge_key(challenge))
    if not raw:
        raise HubError(401, "challenge_expired", "Sign in again")
    return json.loads(raw)


def _challenge_admin(data: dict[str, str]) -> AdminUser | None:
    try:
        return AdminUser.objects.filter(pk=uuid.UUID(data["admin_id"])).first()
    except (KeyError, ValueError):
        return None


@doc(TAG, summary="Sign in, step 2: the code (sets the session cookie)", request=AdminVerifySerializer, auth=[])
@api_view(["POST"])
def verify(request: Request) -> Response:
    body = parse_body(AdminVerifySerializer, request)
    data = _load_challenge(body["challenge"])
    app = registry.ensure_admin_app()
    admin = _challenge_admin(data)
    if admin is None or admin.status != "active":
        raise HubError(401, "challenge_expired", "Sign in again")
    ip = caller_ip(request)
    method = body.get("method", "otp")
    outcome = verify_otp(
        app, code=body["code"],
        request_id=data["request_id"] if method == "otp" else None,
        user_ref=admin_auth.admin_user_ref(admin), purpose="login",
        method=method, ip=ip, client_ip=ip,
    )
    record_verify_outcome(outcome, ip)
    if not outcome.valid:
        if outcome.reason == "locked":
            get_redis().delete(_challenge_key(body["challenge"]))
        return Response(
            {"valid": False, "reason": outcome.reason, "attempts_left": outcome.attempts_left, "retry_after": outcome.retry_after}
        )

    get_redis().delete(_challenge_key(body["challenge"]))
    admin.last_login_at = timezone.now()
    admin.save(update_fields=["last_login_at"])
    # A fresh session (new id) in Redis; the cookie is HttpOnly + SameSite=Strict.
    request.session.flush()
    request.session[admin_auth.SESSION_KEY] = str(admin.id)
    return Response({"valid": True, "admin": _admin_out(admin)})


@doc(TAG, summary="'Send another way': a fresh code, optionally forcing email", request=AdminResendSerializer, auth=[])
@api_view(["POST"])
def resend(request: Request) -> Response:
    body = parse_body(AdminResendSerializer, request)
    data = _load_challenge(body["challenge"])
    app = registry.ensure_admin_app()
    admin = _challenge_admin(data)
    if admin is None:
        raise HubError(401, "challenge_expired", "Sign in again")
    ip = caller_ip(request)
    result = send_otp(
        app, user_ref=admin_auth.admin_user_ref(admin), destination=admin.email,
        purpose="login", channel=body.get("channel"), ip=ip, client_ip=ip,
    )
    data["request_id"] = result.request_id
    get_redis().set(_challenge_key(body["challenge"]), json.dumps(data), ex=CHALLENGE_TTL)
    return Response({"channel_used": result.channel_used, "expires_in": result.expires_in, "resend_after": result.resend_after})


@doc(TAG, summary="Sign out (ends the session)", responses={204: None}, auth=ADMIN_SESSION)
@api_view(["POST"])
def logout(request: Request) -> Response:
    require_admin(request)
    request.session.flush()  # deleted from Redis; the cookie is cleared too
    return no_content()


@doc(TAG, summary="The signed-in admin", auth=ADMIN_SESSION)
@api_view(["GET"])
def me(request: Request) -> Response:
    return Response(_admin_out(require_admin(request)))


@doc(TAG, summary="Link the admin's own MT Authenticator (push 2FA and offline codes)", auth=ADMIN_SESSION)
@api_view(["POST"])
def enroll_my_device(request: Request) -> Response:
    admin = require_admin(request)
    app = registry.ensure_admin_app()
    return Response(create_enrollment(app, admin_auth.admin_user_ref(admin), admin.email))


@doc(TAG, summary="The admin's own linked phones (any role may see and remove their own)", auth=ADMIN_SESSION)
@api_view(["GET"])
def my_devices(request: Request) -> Response:
    admin = require_admin(request)
    app = registry.ensure_admin_app()
    return Response(_devices(app_id=app.id, user_ref=admin_auth.admin_user_ref(admin), status="active"))


@doc(TAG, summary="Remove one of the admin's own phones", responses={204: None}, auth=ADMIN_SESSION)
@api_view(["DELETE"])
def remove_my_device(request: Request, device_id: str) -> Response:
    admin = require_admin(request)
    target = path_uuid(device_id, "device_id")
    app = registry.ensure_admin_app()
    mine = _devices(app_id=app.id, user_ref=admin_auth.admin_user_ref(admin), status="active")
    if str(target) not in {d["id"] for d in mine} or not revoke_device(target):
        raise HubError(404, "not_found", "Unknown or already removed device")
    return no_content()


# --- Hub configuration -------------------------------------------------------------------------

@doc(TAG, summary="Channels, rules and limits this hub runs with", auth=ADMIN_SESSION)
@api_view(["GET"])
def config(request: Request) -> Response:
    require_admin(request)
    channels = get_channels()
    return Response({
        "channels": {c: channels.available(c) for c in CHANNELS},
        "providers": {c: adapter.provider for c, adapter in channels.adapters.items()},
        "purposes": [{"id": p, "label": PURPOSE_LABELS[p]} for p in PURPOSES],
        "default_rules": {p: r.as_dict() for p, r in DEFAULT_RULES.items()},
        "lockout_seconds": settings.LOCKOUT_SECONDS,
        "push_ack_timeout_seconds": settings.PUSH_ACK_TIMEOUT_SECONDS,
        "limits": {
            "ip_sends_per_hour": settings.RL_IP_SENDS_PER_HOUR,
            "destination_sends_per_hour": settings.RL_DESTINATION_SENDS_PER_HOUR,
            "ip_verifies_per_hour": settings.RL_IP_VERIFIES_PER_HOUR,
        },
        "environment": settings.ENVIRONMENT,
        "public_base_url": settings.PUBLIC_BASE_URL,
        # Per-IP limits need the caller's real address: check "client_ip" is yours, not a proxy's.
        "network": {
            "client_ip": caller_ip(request),
            "remote_addr": request.META.get("REMOTE_ADDR"),
            "x_forwarded_for": request.META.get("HTTP_X_FORWARDED_FOR"),
            "trusted_proxy_count": settings.TRUSTED_PROXY_COUNT,
            "client_ip_header": settings.CLIENT_IP_HEADER or None,
        },
    })


# --- Stats -----------------------------------------------------------------------------------

@doc(TAG, summary="Dashboard numbers", auth=ADMIN_SESSION)
@api_view(["GET"])
def get_stats(request: Request) -> Response:
    require_admin(request)
    query = parse_query(StatsQuerySerializer, request)
    data = stats.overview(hours=query["hours"], app_id=query.get("app_id"), tz_offset_minutes=query["tz_offset"])
    data["blocked_now"] = len(_locks())
    data["open_alerts"] = Alert.objects.filter(acknowledged_at__isnull=True).count()
    return Response(data)


# --- Apps, keys and rules ----------------------------------------------------------------------

def _app_out(app: ClientApp) -> dict[str, Any]:
    custom = app.custom_rules or {}
    rules = {
        purpose: {
            "effective": registry.effective_rule(app, purpose).as_dict(),
            "default": DEFAULT_RULES[purpose].as_dict(),
            "custom": purpose in custom,
        }
        for purpose in PURPOSES
    }
    return {
        "id": str(app.id),
        "name": app.name,
        "slug": app.slug,
        "api_key_prefix": app.api_key_prefix,
        "previous_key_expires_at": app.previous_api_key_expires_at,
        "allowed_channels": app.allowed_channels,
        "allowed_purposes": app.allowed_purposes,
        "totp_enabled": app.totp_enabled,
        "rate_limit_per_hour": app.rate_limit_per_hour,
        "status": app.status,
        "is_system": app.is_system,
        "created_at": app.created_at,
        "rules": rules,
    }


def _get_app(app_id: uuid.UUID) -> ClientApp:
    app = ClientApp.objects.filter(pk=app_id).first()
    if app is None:
        raise HubError(404, "not_found", "No such app")
    return app


@doc(TAG, summary="List apps (GET) or register a company app (POST: returns its API key once)", request=AppCreateSerializer, auth=ADMIN_SESSION)
@api_view(["GET", "POST"])
def apps(request: Request) -> Response:
    if request.method == "GET":
        require_admin(request)
        return Response([_app_out(a) for a in ClientApp.objects.order_by("is_system", "name")])
    require_admin_writer(request)
    body = parse_body(AppCreateSerializer, request)
    app, key = registry.create_app(
        name=body["name"], slug=body["slug"], allowed_channels=list(body["allowed_channels"]),
        allowed_purposes=list(body["allowed_purposes"]), totp_enabled=body["totp_enabled"],
        rate_limit_per_hour=body["rate_limit_per_hour"],
    )
    return Response({"app": _app_out(app), "api_key": key}, status=201)


@doc(TAG, summary="One app (GET) or change it (PATCH)", request=AppUpdateSerializer, auth=ADMIN_SESSION)
@api_view(["GET", "PATCH"])
def app_detail(request: Request, app_id: str) -> Response:
    if request.method == "GET":
        require_admin(request)
        return Response(_app_out(_get_app(path_uuid(app_id, "app_id"))))
    require_admin_writer(request)
    target = path_uuid(app_id, "app_id")
    body = parse_body(AppUpdateSerializer, request)
    app = _get_app(target)
    registry.update_app_fields(
        app, name=body.get("name"),
        allowed_channels=list(body["allowed_channels"]) if body.get("allowed_channels") is not None else None,
        allowed_purposes=list(body["allowed_purposes"]) if body.get("allowed_purposes") is not None else None,
        totp_enabled=body.get("totp_enabled"), rate_limit_per_hour=body.get("rate_limit_per_hour"), status=body.get("status"),
    )
    return Response(_app_out(app))


@doc(TAG, summary="Issue a new API key (the old one can keep working for a grace period)", request=RotateKeySerializer, auth=ADMIN_SESSION)
@api_view(["POST"])
def rotate_key(request: Request, app_id: str) -> Response:
    require_admin_writer(request)
    target = path_uuid(app_id, "app_id")
    body = parse_body(RotateKeySerializer, request)
    app = _get_app(target)
    if app.is_system:
        raise HubError(409, "system_app", "The hub's own admin app has no usable API key")
    key = registry.rotate_api_key(app, grace_minutes=body["grace_minutes"])
    return Response({"app": _app_out(app), "api_key": key})


@doc(TAG, summary="Tighten a purpose's validity rule (PUT) or go back to the default (DELETE)", request=RuleSerializer, auth=ADMIN_SESSION)
@api_view(["PUT", "DELETE"])
def app_rule(request: Request, app_id: str, purpose: str) -> Response:
    require_admin_writer(request)
    target = path_uuid(app_id, "app_id")
    if request.method == "DELETE":
        app = _get_app(target)
        registry.reset_rule(app, purpose)
        return Response(_app_out(app))
    body = parse_body(RuleSerializer, request)
    app = _get_app(target)
    registry.set_rule(
        app, purpose, ValidityRule(body["ttl_seconds"], body["max_attempts"], body["resend_wait_seconds"], body["max_per_hour"])
    )
    return Response(_app_out(app))


# --- Logs ------------------------------------------------------------------------------------

def _request_out(req: OtpRequest) -> dict[str, Any]:
    return {
        "id": str(req.id),
        "app_id": str(req.app_id),
        "app_name": req.app.name,
        "user_ref": req.user.user_ref,
        "purpose": req.purpose,
        "channel_used": req.channel_used,
        "status": effective_status(req),
        "created_at": req.created_at,
        "expires_at": req.expires_at,
        "delivered_at": req.delivered_at,
        "verified_at": req.verified_at,
    }


@doc(TAG, summary="OTP requests, newest first (filter and page with `before`)", auth=ADMIN_SESSION)
@api_view(["GET"])
def list_requests(request: Request) -> Response:
    require_admin(request)
    q = parse_query(RequestsQuerySerializer, request)
    now = timezone.now()
    rows = OtpRequest.objects.select_related("app", "user").order_by("-created_at")
    if q.get("app_id"):
        rows = rows.filter(app_id=q["app_id"])
    if q.get("purpose"):
        rows = rows.filter(purpose=q["purpose"])
    if q.get("channel"):
        rows = rows.filter(channel_used=q["channel"])
    if q.get("user_ref"):
        rows = rows.filter(user__user_ref=q["user_ref"])
    if q.get("before"):
        rows = rows.filter(created_at__lt=q["before"])
    status = q.get("status")
    if status == "expired":
        rows = rows.filter(Q(status="expired") | Q(status__in=ACTIVE_STATUSES, expires_at__lte=now))
    elif status in ACTIVE_STATUSES:
        rows = rows.filter(status=status, expires_at__gt=now)
    elif status:
        rows = rows.filter(status=status)
    limit = q["limit"]
    found = list(rows[: limit + 1])
    items = [_request_out(r) for r in found[:limit]]
    next_before = items[-1]["created_at"] if len(found) > limit else None
    return Response({"items": items, "next_before": next_before})


@doc(TAG, summary="One request with its full event trail", auth=ADMIN_SESSION)
@api_view(["GET"])
def get_request(request: Request, request_id: str) -> Response:
    require_admin(request)
    rid = path_uuid(request_id, "request_id")
    req = OtpRequest.objects.select_related("app", "user").filter(pk=rid).first()
    if req is None:
        raise HubError(404, "not_found", "No such request")
    contacts = user_contacts(get_crypto(), req.user)
    out = _request_out(req)
    out["user"] = {"email": mask_email(contacts.email), "phone": mask_phone(contacts.phone)}
    out["events"] = [{**event_view(e), "ip": e.ip} for e in OtpEvent.objects.filter(request_id=req.id).order_by("id")]
    return Response(out)


# --- Blocked users ---------------------------------------------------------------------------

def _locks() -> list[dict[str, Any]]:
    r = get_redis()
    names = list(r.scan_iter(match="otp:*:lock", count=500))
    if not names:
        return []
    pipe = r.pipeline(transaction=False)
    for name in names:
        pipe.get(name)
        pipe.ttl(name)
    values = pipe.execute()
    found = []
    for index, name in enumerate(names):
        raw, ttl = values[index * 2], values[index * 2 + 1]
        try:
            keys = OtpKeys.parse(name[: -len(":lock")])
        except ValueError:
            continue
        if raw is None or ttl is None or int(ttl) <= 0:
            continue
        data = json.loads(raw)
        found.append({
            "app_id": keys.app_id, "purpose": keys.purpose, "user_ref": data.get("user_ref"),
            "locked_at": data.get("locked_at"), "retry_after": int(ttl),
        })
    return found


@doc(TAG, summary="Users locked out after too many wrong codes", auth=ADMIN_SESSION)
@api_view(["GET"])
def blocked(request: Request) -> Response:
    require_admin(request)
    locks = _locks()
    names = {str(a.id): a.name for a in ClientApp.objects.only("id", "name")}
    for lock in locks:
        lock["app_name"] = names.get(lock["app_id"], lock["app_id"])
    return Response(sorted(locks, key=lambda x: -(x["locked_at"] or 0)))


@doc(TAG, summary="Lift a lockout", request=UnlockSerializer, responses={204: None}, auth=ADMIN_SESSION)
@api_view(["POST"])
def unlock(request: Request) -> Response:
    require_admin_writer(request)
    body = parse_body(UnlockSerializer, request)
    app_id = str(body["app_id"])
    keys = OtpKeys(app_id, body["purpose"], get_crypto().user_key(app_id, body["user_ref"]))
    get_redis().delete(keys.lock, keys.attempts)
    return no_content()


# --- Devices ---------------------------------------------------------------------------------

def _devices(*, app_id: Any, user_ref: str | None, status: str | None, limit: int = 100) -> list[dict[str, Any]]:
    rows = Device.objects.select_related("user__app").order_by("-created_at")
    if app_id:
        rows = rows.filter(user__app_id=app_id)
    if user_ref:
        rows = rows.filter(user__user_ref=user_ref)
    if status:
        rows = rows.filter(status=status)
    return [
        {
            "id": str(d.id), "app_id": str(d.user.app_id), "app_name": d.user.app.name, "user_ref": d.user.user_ref,
            "platform": d.platform, "push_provider": d.push_provider, "has_push_token": bool(d.push_token),
            "name": d.name, "totp": d.totp_secret_enc is not None, "status": d.status,
            "last_seen_at": d.last_seen_at, "created_at": d.created_at, "revoked_at": d.revoked_at,
        }
        for d in rows[:limit]
    ]


@doc(TAG, summary="Linked MT Authenticator phones", auth=ADMIN_SESSION)
@api_view(["GET"])
def list_devices(request: Request) -> Response:
    require_admin(request)
    q = parse_query(DevicesQuerySerializer, request)
    return Response(_devices(app_id=q.get("app_id"), user_ref=q.get("user_ref"), status=q.get("status"), limit=q["limit"]))


@doc(TAG, summary="Remove a lost or old phone", responses={204: None}, auth=ADMIN_SESSION)
@api_view(["DELETE"])
def remove_device(request: Request, device_id: str) -> Response:
    require_admin_writer(request)
    target = path_uuid(device_id, "device_id")
    if not revoke_device(target):
        raise HubError(404, "not_found", "Unknown or already removed device")
    return no_content()


# --- Alerts ----------------------------------------------------------------------------------

@doc(TAG, summary="Spike alerts (open ones unless include_acknowledged=true)", auth=ADMIN_SESSION)
@api_view(["GET"])
def list_alerts(request: Request) -> Response:
    require_admin(request)
    q = parse_query(AlertsQuerySerializer, request)
    rows = Alert.objects.order_by("-created_at")
    if not q["include_acknowledged"]:
        rows = rows.filter(acknowledged_at__isnull=True)
    return Response([
        {
            "id": a.id, "kind": a.kind, "app_id": str(a.app_id) if a.app_id else None, "message": a.message,
            "data": a.data, "created_at": a.created_at, "acknowledged_at": a.acknowledged_at,
            "acknowledged_by": a.acknowledged_by,
        }
        for a in rows[:200]
    ])


@doc(TAG, summary="Mark an alert as seen", responses={204: None}, auth=ADMIN_SESSION)
@api_view(["POST"])
def ack_alert(request: Request, alert_id: str) -> Response:
    admin = require_admin(request)
    alert = Alert.objects.filter(pk=path_int(alert_id, "alert_id")).first()
    if alert is None:
        raise HubError(404, "not_found", "No such alert")
    alert.acknowledged_at = timezone.now()
    alert.acknowledged_by = admin.email
    alert.save(update_fields=["acknowledged_at", "acknowledged_by"])
    return no_content()
