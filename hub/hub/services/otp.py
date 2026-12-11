"""Send, verify and status: the three calls company apps make."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..channels import get_channels
from ..crypto import get_crypto
from ..errors import HubError
from ..models import ACTIVE_STATUSES, ClientApp, OtpEvent, OtpRequest
from ..queue import get_queue
from ..redisconn import get_redis
from .events import log_event
from .expiry import CodeRecord, OtpKeys, code_copies, inbox_key, request_index_key
from .generator import new_code
from .inbox import stage_inbox_entry
from .ratelimit import enforce_ip_limit, enforce_send_limits
from .registry import effective_rule
from .router import DeliveryPlan, plan_channels
from .totp import verify_totp
from .users import active_devices, parse_destination, upsert_user, user_contacts
from .validator import Outcome, check_code, lock_remaining

log = logging.getLogger(__name__)


@dataclass
class SendResult:
    request_id: str
    channel_used: str
    expires_in: int
    resend_after: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "channel_used": self.channel_used,
            "expires_in": self.expires_in,
            "resend_after": self.resend_after,
        }


def send_otp(
    app: ClientApp,
    *,
    user_ref: str,
    destination: str | None,
    purpose: str,
    channel: str | None,
    ip: str | None,
    client_ip: str | None,
    message: str | None = None,
) -> SendResult:
    if purpose not in app.allowed_purposes:
        raise HubError(403, "purpose_not_allowed", f"This app may not send codes for '{purpose}'")
    if channel and channel not in app.allowed_channels:
        raise HubError(403, "channel_not_allowed", f"This app may not use the '{channel}' channel")
    if destination is None and channel != "app":
        raise HubError(422, "invalid_destination", "destination is required unless channel is 'app'")
    if message is not None and channel != "app":
        raise HubError(422, "message_not_allowed", "message can only be used with channel 'app'")
    crypto = get_crypto()
    r = get_redis()
    dest = parse_destination(destination, settings.DEFAULT_COUNTRY_CODE) if destination else None
    rule = effective_rule(app, purpose)
    keys = OtpKeys(str(app.id), purpose, crypto.user_key(str(app.id), user_ref))

    remaining = lock_remaining(r, keys)
    if remaining:
        raise HubError(429, "locked", "Too many wrong attempts. Try again later.", retry_after=remaining)
    # Atomic resend gate: only one send per user + purpose per resend window.
    if not r.set(keys.cooldown, 1, ex=rule.resend_wait_seconds, nx=True):
        wait = max(int(r.ttl(keys.cooldown)), 1)
        raise HubError(429, "resend_cooldown", "Please wait before requesting another code.", retry_after=wait)

    written: list[str] = []
    try:
        # One database transaction: if anything below refuses the send, no user or log row changes.
        with transaction.atomic():
            user = upsert_user(crypto, app.id, user_ref, dest)
            devices = active_devices(user.id)
            steps = plan_channels(
                app=app,
                requested=channel,
                destination=dest,
                contacts=user_contacts(crypto, user),
                devices=devices,
                available=set(get_channels().adapters),
            )
            if not steps:
                raise HubError(422, "no_channel_available", "No allowed and configured channel can reach this destination")
            dest_hash = crypto.lookup_hash(dest.kind, dest.value) if dest else None
            enforce_send_limits(app, keys, rule, dest_hash, client_ip)

            generated = new_code(crypto)
            now = int(time.time())
            expires_at = now + rule.ttl_seconds
            device_ids = [str(d.id) for d in devices] if steps[0].channel == "push" else []
            record = CodeRecord(generated.hash, generated.request_id, expires_at, device_ids, user_ref=user_ref)
            plan = DeliveryPlan(
                request_id=generated.request_id,
                code=generated.code,
                app_name=app.name,
                purpose=purpose,
                expires_at=expires_at,
                steps=steps,
                device_ids=device_ids,
                message=message,
                created_at=now,
            )

            # A new code for the same user and purpose cancels the old one.
            old_raw = r.get(keys.code)
            old = CodeRecord.loads(old_raw) if old_raw else None
            ttl = rule.ttl_seconds
            to_inbox = steps[0].channel == "app"
            pipe = r.pipeline(transaction=True)
            if old:
                pipe.delete(*code_copies(keys, old))
            pipe.set(keys.code, record.dumps(), ex=ttl)
            pipe.set(keys.attempts, 0, ex=ttl)
            pipe.set(keys.delivery, plan.seal(crypto), ex=ttl)
            pipe.set(request_index_key(generated.request_id), keys.base, ex=ttl)
            if to_inbox:
                # No provider to wait for: the code is in the app's inbox as soon as this returns.
                stage_inbox_entry(pipe, crypto, keys, plan, ttl)
            pipe.execute()
            written = [
                keys.code, keys.attempts, keys.delivery, request_index_key(generated.request_id),
                inbox_key(keys.app_id, keys.user_key, generated.request_id),
            ]

            if old:
                prev = OtpRequest.objects.select_for_update().filter(pk=old.request_id).first()
                if prev is not None and prev.status in ACTIVE_STATUSES + ("failed",):
                    prev.status = "cancelled"
                    prev.save(update_fields=["status"])
                    log_event(prev.id, "expired", channel=prev.channel_used, detail={"reason": "replaced"})
            req = OtpRequest.objects.create(
                id=uuid.UUID(generated.request_id),
                app=app,
                user=user,
                purpose=purpose,
                channel_used=steps[0].channel,
                status="sent" if to_inbox else "pending",
                expires_at=datetime.fromtimestamp(expires_at, tz=UTC),
            )
            log_event(
                req.id, "requested", channel=steps[0].channel, ip=client_ip or ip,
                # The message itself is not logged: it may name people and is shown only in the inbox.
                detail={
                    "plan": [s.channel for s in steps],
                    "destination": dest.kind if dest else "none",
                    **({"message": True} if message else {}),
                },
            )
            if to_inbox:
                log_event(req.id, "sent", channel="app", detail={"provider": "inbox"})
    except HubError:
        r.delete(keys.cooldown)  # nothing was sent, so don't make the user wait
        raise
    except Exception:
        # The database refused the send: take the new code back out of Redis.
        r.delete(keys.cooldown, *written)
        raise

    if not to_inbox:
        get_queue().enqueue("deliver", request_id=generated.request_id, step=0)
    return SendResult(
        request_id=generated.request_id,
        channel_used=steps[0].channel,
        expires_in=rule.ttl_seconds,
        resend_after=rule.resend_wait_seconds,
    )


def verify_otp(
    app: ClientApp,
    *,
    code: str,
    request_id: str | None,
    user_ref: str | None,
    purpose: str | None,
    method: str,
    ip: str | None,
    client_ip: str | None,
) -> Outcome:
    enforce_ip_limit("vip", client_ip, settings.RL_IP_VERIFIES_PER_HOUR)
    if purpose is not None and purpose not in app.allowed_purposes:
        raise HubError(403, "purpose_not_allowed", f"This app may not verify codes for '{purpose}'")

    if method == "totp":
        if not app.totp_enabled:
            raise HubError(403, "totp_not_enabled", "Offline (TOTP) codes are not enabled for this app")
        assert user_ref is not None and purpose is not None
        return verify_totp(app, user_ref, purpose, code, client_ip or ip)

    if request_id is not None:
        return _verify_by_request(app, request_id, purpose, code)
    assert user_ref is not None and purpose is not None
    keys = OtpKeys(str(app.id), purpose, get_crypto().user_key(str(app.id), user_ref))
    return check_code(keys, effective_rule(app, purpose), code, user_ref=user_ref)


def _verify_by_request(app: ClientApp, request_id: str, purpose: str | None, code: str) -> Outcome:
    # request_ids are private to the app that created them, so only that app may hear "expired".
    r = get_redis()
    base = r.get(request_index_key(request_id))
    if base:
        # The code is live: everything needed is in Redis, so the answer never waits on the database.
        keys = OtpKeys.parse(base)
        if keys.app_id != str(app.id) or (purpose is not None and keys.purpose != purpose):
            return Outcome(False, "invalid")
        raw = r.get(keys.code)
        record = CodeRecord.loads(raw) if raw else None
        if record is not None and record.request_id == request_id and record.user_ref is not None:
            rule = effective_rule(app, keys.purpose)
            return check_code(keys, rule, code, user_ref=record.user_ref, expected_request_id=request_id)

    # The code is gone (used, replaced, locked out or expired), or changed while we looked.
    req = OtpRequest.objects.select_related("user").filter(pk=request_id).first()
    if req is None or req.app_id != app.id or (purpose is not None and req.purpose != purpose):
        return Outcome(False, "invalid")
    keys = OtpKeys(str(app.id), req.purpose, get_crypto().user_key(str(app.id), req.user.user_ref))
    if not r.exists(request_index_key(request_id)):
        remaining = lock_remaining(r, keys)
        if remaining:
            return Outcome(False, "locked", retry_after=remaining, attempts_left=0)
        if req.status == "expired" or (req.status in ACTIVE_STATUSES and req.expires_at <= timezone.now()):
            return Outcome(False, "expired")
        return Outcome(False, "invalid")
    rule = effective_rule(app, req.purpose)
    return check_code(keys, rule, code, user_ref=req.user.user_ref, expected_request_id=request_id)


def record_verify_outcome(outcome: Outcome, ip: str | None) -> None:
    """Write the audit trail for a verification. Runs after the response has been sent."""
    if not outcome.audit_request_id:
        return
    with transaction.atomic():
        req = OtpRequest.objects.select_for_update().filter(pk=outcome.audit_request_id).first()
        if req is None:
            return
        for event in outcome.audit_events:
            if event == "verified":
                req.status = "verified"
                req.verified_at = timezone.now()
                req.save(update_fields=["status", "verified_at"])
                log_event(req.id, "verified", channel=req.channel_used, ip=ip, detail={"attempt": outcome.attempts_used})
            elif event == "failed":
                log_event(
                    req.id, "failed", channel=req.channel_used, ip=ip,
                    detail={"reason": "wrong_code", "attempt": outcome.attempts_used},
                )
            elif event == "locked":
                req.status = "locked"
                req.save(update_fields=["status"])
                log_event(req.id, "locked", channel=req.channel_used, ip=ip)


def safe_record_verify_outcome(outcome: Outcome, ip: str | None) -> None:
    """The audit write after a response: logged, never raised (the caller already has its answer)."""
    try:
        record_verify_outcome(outcome, ip)
    except Exception:  # noqa: BLE001
        log.exception("could not record the verification of %s", outcome.audit_request_id)


def effective_status(req: OtpRequest) -> str:
    if req.status in ACTIVE_STATUSES and req.expires_at <= timezone.now():
        return "expired"
    return req.status


def event_view(event: OtpEvent) -> dict[str, Any]:
    return {
        "event": event.event,
        "channel": event.channel,
        "created_at": event.created_at,
        "detail": event.detail or {},
    }


def get_status(app: ClientApp, request_id: str) -> dict[str, Any]:
    req = OtpRequest.objects.filter(pk=request_id, app_id=app.id).first()
    if req is None:
        raise HubError(404, "not_found", "No such request for this app")
    events = OtpEvent.objects.filter(request_id=req.id).order_by("id")
    return {
        "request_id": str(req.id),
        "purpose": req.purpose,
        "status": effective_status(req),
        "channel_used": req.channel_used,
        "created_at": req.created_at,
        "expires_at": req.expires_at,
        "delivered_at": req.delivered_at,
        "verified_at": req.verified_at,
        "events": [event_view(e) for e in events],
    }
