"""OTP Receiver: one adapter per channel behind a common interface."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from ..rules import BUILTIN_CHANNELS
from .base import ChannelAdapter, DeliveryError, DeliveryResult, OutboundMessage
from .email import SmtpEmailAdapter, build_email_adapter
from .push import build_push_adapter
from .sms import build_sms_adapter
from .whatsapp import build_whatsapp_adapter

__all__ = [
    "ChannelAdapter",
    "ChannelRegistry",
    "DeliveryError",
    "DeliveryResult",
    "OutboundMessage",
    "build_channels",
    "get_channels",
    "set_channels",
]


@dataclass
class ChannelRegistry:
    adapters: dict[str, ChannelAdapter] = field(default_factory=dict)

    def get(self, channel: str) -> ChannelAdapter | None:
        return self.adapters.get(channel)

    def available(self, channel: str) -> bool:
        return channel in self.adapters or channel in BUILTIN_CHANNELS

    def available_set(self) -> set[str]:
        return set(self.adapters) | set(BUILTIN_CHANNELS)

    @property
    def email(self) -> ChannelAdapter | None:
        adapter = self.adapters.get("email")
        return adapter if hasattr(adapter, "send_notice") else None

    def close(self) -> None:
        for adapter in self.adapters.values():
            adapter.close()


def build_channels() -> ChannelRegistry:
    registry = ChannelRegistry()
    for adapter in (build_push_adapter(), build_email_adapter(), build_sms_adapter(), build_whatsapp_adapter()):
        if adapter is not None:
            registry.adapters[adapter.channel] = adapter
    return registry


_registry: ChannelRegistry | None = None
_lock = threading.Lock()


def get_channels() -> ChannelRegistry:
    """The configured adapters, built once per process."""
    global _registry
    if _registry is None:
        with _lock:
            if _registry is None:
                _registry = build_channels()
    return _registry


def set_channels(registry: ChannelRegistry | None) -> None:
    """Swap the adapters (tests use fakes); None rebuilds them from settings on next use."""
    global _registry
    _registry = registry


# Kept for type checks elsewhere.
EmailAdapter = SmtpEmailAdapter
