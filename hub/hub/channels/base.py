"""The common interface every channel adapter (OTP Receiver) implements."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from ..rules import PURPOSE_LABELS


@dataclass
class OutboundMessage:
    request_id: str
    channel: str
    to: str  # email address, E.164 phone number, or push token
    app_name: str
    purpose: str
    expires_in: int  # seconds left on the code
    code: str | None = None  # None for push: a push only signals the app to fetch the code
    device_id: str | None = None
    push_provider: str | None = None

    @property
    def purpose_label(self) -> str:
        return PURPOSE_LABELS.get(self.purpose, self.purpose)

    @property
    def minutes(self) -> int:
        return max(1, math.ceil(self.expires_in / 60))


@dataclass
class DeliveryResult:
    provider: str
    provider_ref: str | None = None


class DeliveryError(Exception):
    """A channel could not take the message. The router then tries the next channel."""

    def __init__(self, reason: str, *, permanent: bool = False, invalid_target: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.permanent = permanent
        self.invalid_target = invalid_target


class ChannelAdapter(ABC):
    channel: ClassVar[str]
    provider: str

    @abstractmethod
    def deliver(self, message: OutboundMessage) -> DeliveryResult: ...

    def close(self) -> None:  # noqa: B027 - optional hook
        return None
