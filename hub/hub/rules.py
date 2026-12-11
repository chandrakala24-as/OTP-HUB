"""Validity rules: the proposed defaults from the design, and the "tighten only" check.

Every code is 6 digits, works once, and is tied to one app, one user and one purpose.
Each client app may tighten these defaults in the Client Registry, never loosen them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

CODE_LENGTH = 6

PURPOSES: tuple[str, ...] = ("login", "signup", "password_reset", "payment", "gate_pass")
PURPOSE_LABELS: dict[str, str] = {
    "login": "login",
    "signup": "sign-up",
    "password_reset": "password reset",
    "payment": "payment confirmation",
    "gate_pass": "gate pass approval",
}

# Delivery channels. Push goes to the MT Authenticator app; email/SMS/WhatsApp are fallbacks.
# "app" puts the code in the company app's own OTP inbox (GET /v1/otp/inbox). It is built in
# (no provider), never chosen automatically, and used only when the app asks for it.
CHANNELS: tuple[str, ...] = ("push", "email", "sms", "whatsapp", "app")
FALLBACK_CHANNELS: tuple[str, ...] = ("email", "sms", "whatsapp")
BUILTIN_CHANNELS: tuple[str, ...] = ("app",)


@dataclass(frozen=True)
class ValidityRule:
    ttl_seconds: int
    max_attempts: int
    resend_wait_seconds: int
    max_per_hour: int

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


DEFAULT_RULES: dict[str, ValidityRule] = {
    #                         expiry   wrong   resend  sends/h
    "login": ValidityRule(5 * 60, 5, 60, 5),
    "signup": ValidityRule(10 * 60, 5, 60, 5),
    "password_reset": ValidityRule(10 * 60, 3, 60, 3),
    "payment": ValidityRule(2 * 60, 3, 30, 3),
    "gate_pass": ValidityRule(10 * 60, 3, 60, 5),
}

# Hard floors/ceilings so a "tightened" rule is still usable.
MIN_TTL_SECONDS = 30
MAX_RESEND_WAIT_SECONDS = 3600


def tightening_violations(purpose: str, rule: ValidityRule) -> list[str]:
    """Return human-readable problems if `rule` is looser than the default (or unusable)."""
    default = DEFAULT_RULES[purpose]
    problems: list[str] = []
    if rule.ttl_seconds > default.ttl_seconds:
        problems.append(f"ttl_seconds can be at most {default.ttl_seconds}")
    if rule.ttl_seconds < MIN_TTL_SECONDS:
        problems.append(f"ttl_seconds must be at least {MIN_TTL_SECONDS}")
    if rule.max_attempts > default.max_attempts:
        problems.append(f"max_attempts can be at most {default.max_attempts}")
    if rule.max_attempts < 1:
        problems.append("max_attempts must be at least 1")
    if rule.resend_wait_seconds < default.resend_wait_seconds:
        problems.append(f"resend_wait_seconds must be at least {default.resend_wait_seconds}")
    if rule.resend_wait_seconds > MAX_RESEND_WAIT_SECONDS:
        problems.append(f"resend_wait_seconds can be at most {MAX_RESEND_WAIT_SECONDS}")
    if rule.max_per_hour > default.max_per_hour:
        problems.append(f"max_per_hour can be at most {default.max_per_hour}")
    if rule.max_per_hour < 1:
        problems.append("max_per_hour must be at least 1")
    return problems
