"""SMS adapter with three providers: MSG91, Fast2SMS (both need DLT registration in India) and Twilio."""

from __future__ import annotations

from typing import Protocol

import httpx
from django.conf import settings

from . import templates
from .base import ChannelAdapter, DeliveryError, DeliveryResult, OutboundMessage


class SmsProvider(Protocol):
    name: str

    def send(self, msg: OutboundMessage, text: str) -> str: ...


def _digits(e164: str) -> str:
    return e164.lstrip("+")


def _raise_for(provider: str, resp: httpx.Response) -> None:
    if resp.status_code in (400, 404, 422):
        raise DeliveryError(f"{provider} rejected the message ({resp.status_code})", permanent=True)
    raise DeliveryError(f"{provider} returned {resp.status_code}")


class Msg91Provider:
    """MSG91 Flow API. The DLT-approved template is configured in MSG91; we pass its variables."""

    name = "msg91"
    URL = "https://control.msg91.com/api/v5/flow"

    def __init__(self, http: httpx.Client) -> None:
        if not (settings.MSG91_AUTH_KEY and settings.MSG91_TEMPLATE_ID):
            raise ValueError("MSG91_AUTH_KEY and MSG91_TEMPLATE_ID are required")
        self._http = http

    def send(self, msg: OutboundMessage, text: str) -> str:
        recipient = {
            "mobiles": _digits(msg.to),
            settings.MSG91_VAR_CODE: msg.code,
            settings.MSG91_VAR_APP: msg.app_name,
            settings.MSG91_VAR_MINUTES: str(msg.minutes),
        }
        resp = self._http.post(
            self.URL,
            json={"template_id": settings.MSG91_TEMPLATE_ID, "short_url": "0", "recipients": [recipient]},
            headers={"authkey": settings.MSG91_AUTH_KEY, "accept": "application/json"},
        )
        if resp.status_code != 200:
            _raise_for(self.name, resp)
        body = resp.json()
        if body.get("type") != "success":
            raise DeliveryError(f"msg91 error: {body.get('message', 'unknown')}")
        return str(body.get("message") or body.get("request_id") or "")


class Fast2SmsProvider:
    """Fast2SMS DLT route. Only delivers to Indian (+91) numbers."""

    name = "fast2sms"
    URL = "https://www.fast2sms.com/dev/bulkV2"

    def __init__(self, http: httpx.Client) -> None:
        if not (settings.FAST2SMS_API_KEY and settings.FAST2SMS_SENDER_ID and settings.FAST2SMS_MESSAGE_ID):
            raise ValueError("FAST2SMS_API_KEY, FAST2SMS_SENDER_ID and FAST2SMS_MESSAGE_ID are required")
        self._http = http

    def send(self, msg: OutboundMessage, text: str) -> str:
        if not msg.to.startswith("+91"):
            raise DeliveryError("Fast2SMS only delivers to Indian numbers", permanent=True, invalid_target=True)
        resp = self._http.post(
            self.URL,
            json={
                "route": "dlt",
                "sender_id": settings.FAST2SMS_SENDER_ID,
                "message": settings.FAST2SMS_MESSAGE_ID,
                "variables_values": f"{msg.code}|{msg.app_name}|{msg.minutes}|",
                "numbers": msg.to[3:],
                "flash": 0,
            },
            headers={"authorization": settings.FAST2SMS_API_KEY},
        )
        if resp.status_code != 200:
            _raise_for(self.name, resp)
        body = resp.json()
        if not body.get("return"):
            raise DeliveryError(f"fast2sms error: {body.get('message', 'unknown')}")
        return str(body.get("request_id", ""))


class TwilioProvider:
    name = "twilio"

    def __init__(self, http: httpx.Client) -> None:
        if not (settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN):
            raise ValueError("TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN are required")
        if not (settings.TWILIO_FROM_NUMBER or settings.TWILIO_MESSAGING_SERVICE_SID):
            raise ValueError("TWILIO_FROM_NUMBER or TWILIO_MESSAGING_SERVICE_SID is required")
        self._http = http

    def send(self, msg: OutboundMessage, text: str) -> str:
        data = {"To": msg.to, "Body": text, "StatusCallback": f"{settings.PUBLIC_BASE_URL}/v1/webhooks/twilio"}
        if settings.TWILIO_MESSAGING_SERVICE_SID:
            data["MessagingServiceSid"] = settings.TWILIO_MESSAGING_SERVICE_SID
        else:
            data["From"] = settings.TWILIO_FROM_NUMBER
        resp = self._http.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{settings.TWILIO_ACCOUNT_SID}/Messages.json",
            data=data,
            auth=(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN),
        )
        if resp.status_code not in (200, 201):
            if resp.status_code == 400 and "21211" in resp.text:  # invalid 'To' number
                raise DeliveryError("phone number is not valid", permanent=True, invalid_target=True)
            _raise_for(self.name, resp)
        return str(resp.json().get("sid", ""))


class SmsAdapter(ChannelAdapter):
    channel = "sms"

    def __init__(self, provider: SmsProvider, template: str, http: httpx.Client) -> None:
        self.provider = provider.name
        self._provider = provider
        self._template = template
        self._http = http

    def deliver(self, message: OutboundMessage) -> DeliveryResult:
        text = templates.sms_text(self._template, message)
        try:
            ref = self._provider.send(message, text)
        except httpx.HTTPError as exc:
            raise DeliveryError(f"{self.provider} unreachable: {type(exc).__name__}") from exc
        return DeliveryResult(provider=self.provider, provider_ref=ref)

    def close(self) -> None:
        self._http.close()


def build_sms_adapter() -> SmsAdapter | None:
    if settings.SMS_PROVIDER == "disabled":
        return None
    http = httpx.Client(timeout=15.0)
    providers = {"msg91": Msg91Provider, "fast2sms": Fast2SmsProvider, "twilio": TwilioProvider}
    provider = providers[settings.SMS_PROVIDER](http)
    return SmsAdapter(provider, settings.SMS_TEMPLATE, http)
