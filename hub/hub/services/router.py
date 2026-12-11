"""OTP Router: chooses how to deliver each code.

Push if the user has a registered MT Authenticator device; otherwise email or SMS (or
WhatsApp) as the app allows. If push isn't acknowledged within 20 seconds, or a channel
fails, delivery moves to the next step of the plan.

The "app" channel (the company app's own OTP inbox) is never chosen automatically and has
no fallback: when an app asks for it, the code goes to that inbox and nowhere else.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

import redis
from cryptography.exceptions import InvalidTag

from ..crypto import Crypto
from ..errors import HubError
from ..models import ClientApp, Device
from .expiry import OtpKeys, request_index_key
from .users import Contacts, Destination


@dataclass
class Step:
    channel: str
    to: str | None = None  # email or phone; None for push and app


@dataclass
class DeliveryPlan:
    """Stored AES-GCM-sealed in Redis for the code's lifetime so fallbacks can resend it."""

    request_id: str
    code: str
    app_name: str
    purpose: str
    expires_at: int
    steps: list[Step]
    device_ids: list[str] = field(default_factory=list)
    index: int = 0
    message: str | None = None  # shown with the code in the app inbox
    created_at: int = 0

    def seal(self, crypto: Crypto) -> str:
        return crypto.encrypt(json.dumps(asdict(self)), context=f"plan:{self.request_id}")

    @classmethod
    def unseal(cls, crypto: Crypto, request_id: str, token: str) -> "DeliveryPlan":
        data = json.loads(crypto.decrypt(token, context=f"plan:{request_id}"))
        data["steps"] = [Step(**s) for s in data["steps"]]
        return cls(**data)


def plan_channels(
    *,
    app: ClientApp,
    requested: str | None,
    destination: Destination | None,
    contacts: Contacts,
    devices: list[Device],
    available: set[str],
) -> list[Step]:
    allowed = set(app.allowed_channels)

    def usable(channel: str) -> bool:
        return channel in allowed and channel in available

    if requested == "app":
        # The company app shows the code itself, in its own OTP section.
        return [Step("app")]

    email = destination.value if destination and destination.kind == "email" else contacts.email
    phone = destination.value if destination and destination.kind == "phone" else contacts.phone

    def contact_step(channel: str) -> Step | None:
        target = email if channel == "email" else phone
        return Step(channel, target) if target else None

    if requested and requested != "push":
        # The user picked this channel ("Send another way"): use it and only it.
        if requested not in available:
            raise HubError(503, "channel_unavailable", f"The {requested} channel is not configured on this hub")
        step = contact_step(requested)
        if step is None:
            kind = "an email address" if requested == "email" else "a phone number"
            raise HubError(422, "destination_mismatch", f"The {requested} channel needs {kind} as destination")
        return [step]

    steps: list[Step] = []
    if requested == "push" or requested is None:
        if usable("push") and devices:
            steps.append(Step("push"))
        elif requested == "push":
            if "push" not in available:
                raise HubError(503, "channel_unavailable", "Push is not configured on this hub")
            raise HubError(422, "no_device", "The user has no registered MT Authenticator device")

    # Fallbacks: the destination's own channel first, then other known contacts.
    by_email = destination is None or destination.kind == "email"
    order = ["email", "sms", "whatsapp"] if by_email else ["sms", "whatsapp", "email"]
    for channel in order:
        if usable(channel) and all(s.channel != channel for s in steps):
            step = contact_step(channel)
            if step:
                steps.append(step)
    return steps


def load_plan(r: redis.Redis, crypto: Crypto, request_id: str) -> tuple[OtpKeys, DeliveryPlan] | None:
    """Find the live plan for a request; None once the code is verified, replaced or expired."""
    base = r.get(request_index_key(request_id))
    if not base:
        return None
    keys = OtpKeys.parse(base)
    token = r.get(keys.delivery)
    if not token:
        return None
    try:
        plan = DeliveryPlan.unseal(crypto, request_id, token)
    except (InvalidTag, ValueError):
        return None  # the slot already holds a newer code's plan
    if plan.request_id != request_id:
        return None
    return keys, plan


def save_plan(r: redis.Redis, crypto: Crypto, keys: OtpKeys, plan: DeliveryPlan) -> None:
    r.set(keys.delivery, plan.seal(crypto), keepttl=True, xx=True)
