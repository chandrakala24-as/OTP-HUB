"""Delivery jobs, run from the queue: push first, then fallbacks.

    deliver(step)       send through plan.steps[step]; on failure move to step + 1
    push_timeout(step)  20 s after a push: if the app hasn't acknowledged, fall back
    provider_failed()   a webhook reported a failed SMS/email/WhatsApp: fall back
"""

from __future__ import annotations

import json
import logging
import time

from django.conf import settings

from ..channels import DeliveryError, OutboundMessage, get_channels
from ..crypto import get_crypto, seal_for_device
from ..models import Device, OtpRequest
from ..queue import get_queue
from ..redisconn import get_redis
from ..rules import PURPOSE_LABELS
from . import tracker
from .expiry import device_pending_index_key, device_pending_key
from .router import DeliveryPlan, Step, load_plan, save_plan

log = logging.getLogger(__name__)

DELIVERABLE = ("pending", "sent")


def _status(request_id: str) -> str | None:
    return OtpRequest.objects.filter(pk=request_id).values_list("status", flat=True).first()


def deliver(request_id: str, step: int = 0) -> None:
    r = get_redis()
    crypto = get_crypto()
    loaded = load_plan(r, crypto, request_id)
    if loaded is None:
        return  # already verified, replaced, locked out or expired
    keys, plan = loaded
    if _status(request_id) not in DELIVERABLE:
        return
    if step >= len(plan.steps):
        tracker.mark_all_channels_failed(request_id)
        return
    expires_in = plan.expires_at - int(time.time())
    if expires_in <= 0:
        return
    plan.index = step
    save_plan(r, crypto, keys, plan)

    current = plan.steps[step]
    if current.channel == "app":
        return  # written to the app inbox when the code was created
    if current.channel == "push":
        _deliver_push(plan, step, expires_in)
    else:
        _deliver_direct(plan, current, step, expires_in)


def _deliver_direct(plan: DeliveryPlan, current: Step, step: int, expires_in: int) -> None:
    adapter = get_channels().get(current.channel)
    is_last = step + 1 >= len(plan.steps)
    if adapter is None or not current.to:
        tracker.mark_delivery_failed(plan.request_id, current.channel, "channel_not_configured", final=is_last)
        deliver(plan.request_id, step + 1)
        return
    message = OutboundMessage(
        request_id=plan.request_id,
        channel=current.channel,
        to=current.to,
        app_name=plan.app_name,
        purpose=plan.purpose,
        expires_in=expires_in,
        code=plan.code,
    )
    try:
        result = adapter.deliver(message)
    except DeliveryError as exc:
        log.warning("%s delivery failed for %s: %s", current.channel, plan.request_id, exc.reason)
        tracker.mark_delivery_failed(plan.request_id, current.channel, exc.reason, final=is_last)
        deliver(plan.request_id, step + 1)
        return
    tracker.mark_sent(plan.request_id, current.channel, provider=result.provider, provider_ref=result.provider_ref)


def _deliver_push(plan: DeliveryPlan, step: int, expires_in: int) -> None:
    rid = plan.request_id
    r = get_redis()
    adapter = get_channels().get("push")
    devices = list(Device.objects.filter(id__in=plan.device_ids, status="active"))

    pushed = 0
    for device in devices:
        # The code waits for the device sealed to its own key; only that phone can open it.
        payload = json.dumps(
            {"code": plan.code, "request_id": rid, "app": plan.app_name, "purpose": plan.purpose, "expires_at": plan.expires_at}
        )
        entry = {
            "request_id": rid,
            "app_name": plan.app_name,
            "purpose": plan.purpose,
            "purpose_label": PURPOSE_LABELS.get(plan.purpose, plan.purpose),
            "expires_at": plan.expires_at,
            "sealed": seal_for_device(device.public_key, payload, aad=f"{rid}:{device.id}"),
        }
        pipe = r.pipeline(transaction=True)
        pipe.set(device_pending_key(str(device.id), rid), json.dumps(entry), ex=expires_in)
        pipe.sadd(device_pending_index_key(str(device.id)), rid)
        pipe.expire(device_pending_index_key(str(device.id)), 3600)
        pipe.execute()

        if adapter is None or not device.push_token or device.push_provider == "none":
            continue
        message = OutboundMessage(
            request_id=rid,
            channel="push",
            to=device.push_token,
            app_name=plan.app_name,
            purpose=plan.purpose,
            expires_in=expires_in,
            device_id=str(device.id),
            push_provider=device.push_provider,
        )
        try:
            result = adapter.deliver(message)
        except DeliveryError as exc:
            tracker.mark_delivery_failed(rid, "push", exc.reason)
            if exc.invalid_target:
                # Stale token: the app registers a fresh one on its next launch.
                Device.objects.filter(pk=device.pk, push_token=device.push_token).update(push_token=None)
            continue
        pushed += 1
        tracker.mark_sent(
            rid, "push", provider=result.provider, provider_ref=result.provider_ref, detail={"device_id": str(device.id)}
        )

    if pushed:
        get_queue().enqueue("push_timeout", delay=settings.PUSH_ACK_TIMEOUT_SECONDS, request_id=rid, step=step)
        return
    # No push could be sent at all: don't make the user wait 20 seconds for nothing.
    tracker.mark_delivery_failed(rid, "push", "no_push_sent", final=step + 1 >= len(plan.steps))
    deliver(rid, step + 1)


def push_timeout(request_id: str, step: int) -> None:
    loaded = load_plan(get_redis(), get_crypto(), request_id)
    if loaded is None:
        return
    _, plan = loaded
    if plan.index != step or _status(request_id) not in DELIVERABLE:
        return  # acknowledged (delivered), verified, or already moved on
    tracker.mark_delivery_failed(request_id, "push", "push_not_acknowledged")
    if step + 1 < len(plan.steps):
        deliver(request_id, step + 1)


def provider_failed(request_id: str, channel: str) -> None:
    loaded = load_plan(get_redis(), get_crypto(), request_id)
    if loaded is None:
        return
    _, plan = loaded
    if plan.steps[plan.index].channel != channel or _status(request_id) not in DELIVERABLE:
        return
    if plan.index + 1 < len(plan.steps):
        deliver(request_id, plan.index + 1)
    else:
        tracker.mark_all_channels_failed(request_id)
