"""WhatsApp adapter: Meta WhatsApp Cloud API with an approved *authentication* template."""

from __future__ import annotations

import httpx
from django.conf import settings

from .base import ChannelAdapter, DeliveryError, DeliveryResult, OutboundMessage


class WhatsAppAdapter(ChannelAdapter):
    channel = "whatsapp"
    provider = "meta"

    def __init__(self, http: httpx.Client | None = None) -> None:
        if not (settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID and settings.WHATSAPP_TEMPLATE_NAME):
            raise ValueError("WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_TEMPLATE_NAME are required")
        self._http = http or httpx.Client(timeout=15.0)

    def deliver(self, message: OutboundMessage) -> DeliveryResult:
        components: list[dict] = [{"type": "body", "parameters": [{"type": "text", "text": message.code}]}]
        if settings.WHATSAPP_COPY_CODE_BUTTON:
            components.append(
                {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": message.code}]}
            )
        payload = {
            "messaging_product": "whatsapp",
            "to": message.to.lstrip("+"),
            "type": "template",
            "template": {
                "name": settings.WHATSAPP_TEMPLATE_NAME,
                "language": {"code": settings.WHATSAPP_TEMPLATE_LANGUAGE},
                "components": components,
            },
        }
        try:
            resp = self._http.post(
                f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages",
                json=payload,
                headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}"},
            )
        except httpx.HTTPError as exc:
            raise DeliveryError(f"WhatsApp unreachable: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            permanent = resp.status_code in (400, 404)
            raise DeliveryError(f"WhatsApp returned {resp.status_code}", permanent=permanent)
        messages = resp.json().get("messages") or [{}]
        return DeliveryResult(provider=self.provider, provider_ref=str(messages[0].get("id", "")))

    def close(self) -> None:
        self._http.close()


def build_whatsapp_adapter() -> WhatsAppAdapter | None:
    return WhatsAppAdapter() if settings.WHATSAPP_PROVIDER == "meta" else None
