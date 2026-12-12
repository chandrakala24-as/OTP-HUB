"""Delivery callbacks from SMS, email and WhatsApp providers (feeds the Delivery Tracker).

Authentication per provider:
  twilio    X-Twilio-Signature (HMAC-SHA1 with the auth token)
  whatsapp  X-Hub-Signature-256 (HMAC-SHA256 with the Meta app secret)
  msg91, fast2sms, ses   ?token=<WEBHOOK_SECRET> in the callback URL you configure
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import uuid
from typing import Any
from urllib.parse import parse_qsl, urlparse

import httpx
from django.conf import settings
from django.http import HttpResponse
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from ..errors import HubError
from ..queue import get_queue
from ..services import tracker
from .common import doc

log = logging.getLogger(__name__)

TAG = "Provider webhooks"
DELIVERED = {"1", "delivered", "delivrd", "read", "success", "delivery"}
FAILED = {"2", "9", "16", "17", "25", "26", "failed", "undelivered", "rejected", "ndnc", "bounce", "complaint", "expired"}
SNS_HOST = re.compile(r"^sns\.[a-z0-9-]+\.amazonaws\.com(\.cn)?$")
CHANNEL_OF = {"twilio": "sms", "msg91": "sms", "fast2sms": "sms", "whatsapp": "whatsapp", "ses": "email"}


def twilio_signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    payload = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()).decode()


def _check_token(request: Request) -> None:
    # Prefer the X-Webhook-Token header: query strings end up in access and proxy logs.
    # ?token= still works for providers that can't send custom headers.
    given = request.META.get("HTTP_X_WEBHOOK_TOKEN") or request.query_params.get("token", "")
    if not hmac.compare_digest(given.encode(), settings.WEBHOOK_SECRET.encode()):
        raise HubError(401, "unauthorized", "Bad webhook token")


def _classify(status: str | None) -> str | None:
    value = (status or "").strip().lower()
    if value in DELIVERED:
        return "delivered"
    if value in FAILED:
        return "failed"
    return None


def _apply(provider: str, ref: str | None, status: str | None, *, request_id: str | None = None) -> bool:
    outcome = _classify(status)
    if outcome is None:
        return False
    channel = None
    if request_id is None:
        if not ref:
            return False
        found = tracker.find_by_provider_ref(ref)
        if found is None:
            return False
        request_id, channel = found
    channel = channel or CHANNEL_OF[provider]
    if outcome == "delivered":
        tracker.mark_delivered(request_id, channel, detail={"provider": provider})
    else:
        tracker.mark_delivery_failed(request_id, channel, f"{provider}:{(status or '').lower()}", provider_ref=ref)
        get_queue().enqueue("provider_failed", request_id=request_id, channel=channel)
    return True


def _json_or_form(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return dict(parse_qsl(raw.decode(errors="replace")))


def _whatsapp_verify(request: Request) -> HttpResponse:
    q = request.query_params
    expected = settings.WHATSAPP_VERIFY_TOKEN
    if q.get("hub.mode") == "subscribe" and expected and hmac.compare_digest(
        q.get("hub.verify_token", "").encode(), expected.encode()
    ):
        return HttpResponse(q.get("hub.challenge", ""), content_type="text/plain; charset=utf-8")
    raise HubError(403, "forbidden", "Verification failed")


@doc(TAG, summary="Delivery callbacks", auth=[])
@api_view(["GET", "POST"])
def provider_callback(request: Request, provider: str) -> Response | HttpResponse:
    if request.method == "GET":
        if provider != "whatsapp":
            raise HubError(405, "method_not_allowed", 'Method "GET" not allowed.')
        return _whatsapp_verify(request)

    raw = request._request.body  # signatures cover the exact bytes; never parsed by DRF
    applied = 0

    if provider == "twilio":
        if not settings.TWILIO_AUTH_TOKEN:
            raise HubError(404, "not_found", "Twilio is not configured")
        params = dict(parse_qsl(raw.decode(errors="replace")))
        query = request.META.get("QUERY_STRING", "")
        url = settings.PUBLIC_BASE_URL + request.path + (f"?{query}" if query else "")
        expected = twilio_signature(settings.TWILIO_AUTH_TOKEN, url, params)
        if not hmac.compare_digest(expected.encode(), request.META.get("HTTP_X_TWILIO_SIGNATURE", "").encode()):
            raise HubError(401, "unauthorized", "Bad Twilio signature")
        applied += _apply("twilio", params.get("MessageSid"), params.get("MessageStatus"))

    elif provider == "whatsapp":
        if not settings.WHATSAPP_APP_SECRET:
            raise HubError(404, "not_found", "WhatsApp is not configured")
        digest = hmac.new(settings.WHATSAPP_APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(f"sha256={digest}".encode(), request.META.get("HTTP_X_HUB_SIGNATURE_256", "").encode()):
            raise HubError(401, "unauthorized", "Bad WhatsApp signature")
        body = json.loads(raw or b"{}")
        for entry in body.get("entry", []):
            for change in entry.get("changes", []):
                for st in change.get("value", {}).get("statuses", []):
                    applied += _apply("whatsapp", st.get("id"), st.get("status"))

    elif provider in ("msg91", "fast2sms"):
        _check_token(request)
        body = _json_or_form(raw)
        reports = body.get("data", body) if isinstance(body, dict) else body
        for report in reports if isinstance(reports, list) else [reports]:
            if not isinstance(report, dict):
                continue
            ref = report.get("requestId") or report.get("request_id") or report.get("id")
            status = report.get("status") or report.get("report_status") or report.get("desc")
            applied += _apply(provider, str(ref) if ref else None, str(status) if status is not None else None)

    elif provider == "ses":
        _check_token(request)
        envelope = json.loads(raw or b"{}")
        if envelope.get("Type") == "SubscriptionConfirmation":
            subscribe_url = envelope.get("SubscribeURL", "")
            parsed = urlparse(subscribe_url)
            if parsed.scheme != "https" or not SNS_HOST.match(parsed.hostname or ""):
                raise HubError(400, "bad_request", "Unexpected SubscribeURL")
            with httpx.Client(timeout=10) as client:
                client.get(subscribe_url)
            return Response({"ok": True, "subscribed": True})
        message = envelope.get("Message", envelope)
        message = json.loads(message) if isinstance(message, str) else message
        kind = message.get("notificationType") or message.get("eventType")
        mail = message.get("mail", {})
        headers = {h.get("name", "").lower(): h.get("value") for h in mail.get("headers", [])}
        request_id = headers.get("x-mt-otp-request")
        try:
            request_id = str(uuid.UUID(request_id)) if request_id else None
        except ValueError:
            request_id = None
        ref = mail.get("commonHeaders", {}).get("messageId")
        if request_id and not tracker.find_by_provider_ref(ref or ""):
            ref = None
        applied += _apply("ses", ref, kind, request_id=request_id if not ref else None)

    else:
        raise HubError(404, "not_found", "Unknown provider")

    return Response({"ok": True, "applied": applied})
