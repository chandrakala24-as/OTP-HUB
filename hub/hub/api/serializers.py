"""Request bodies and query strings, validated with DRF serializers.

Bodies are strict, as in the first hub: unknown fields are refused, and error messages never
repeat what was sent (a mistyped code or key must not be reflected back or logged).
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from ..rules import CHANNELS, PURPOSES

UUID_ERRORS = {"invalid": "Must be a valid UUID."}


class Choice(serializers.ChoiceField):
    """A choice whose error lists the options instead of echoing the input."""

    def __init__(self, choices: tuple[str, ...] | list[str], **kwargs: Any) -> None:
        super().__init__(choices, **kwargs)
        self.error_messages["invalid_choice"] = "Must be one of: " + ", ".join(choices)


class StrictSerializer(serializers.Serializer):
    """Refuses fields it doesn't know (pydantic's extra="forbid" in the first hub)."""

    def to_internal_value(self, data: Any) -> Any:
        if hasattr(data, "keys"):
            unknown = sorted(set(data.keys()) - set(self.fields))
            if unknown:
                raise serializers.ValidationError({name: ["Extra inputs are not permitted"] for name in unknown})
        return super().to_internal_value(data)


# Optional fields: may be left out or sent as null.
OPT: dict[str, Any] = {"required": False, "allow_null": True}


# --- Company app API -------------------------------------------------------------------------

class SendSerializer(StrictSerializer):
    user_ref = serializers.CharField(min_length=1, max_length=255, help_text="The app's own id for the user")
    destination = serializers.CharField(
        min_length=3, max_length=320,
        help_text="Email address or phone number. Optional only when channel is 'app'.",
        **OPT,
    )
    purpose = Choice(PURPOSES)
    channel = Choice(
        CHANNELS,
        help_text="Force a channel, e.g. when the user taps 'Send another way'. "
        "'app' puts the code in your app's OTP inbox (GET /v1/otp/inbox) and nowhere else.",
        **OPT,
    )
    message = serializers.CharField(
        min_length=1, max_length=300,
        help_text="Only with channel 'app': a short note shown with the code in the inbox, "
        "e.g. 'Gate pass for Ravi, out 12 Dec 5 PM, back 14 Dec 6 PM'.",
        **OPT,
    )
    client_ip = serializers.IPAddressField(protocol="both", help_text="End user's IP, for per-IP rate limits", **OPT)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs.get("channel") != "app":
            if attrs.get("destination") is None:
                raise serializers.ValidationError("destination is required unless channel is 'app'")
            if attrs.get("message") is not None:
                raise serializers.ValidationError("message can only be used with channel 'app'")
        return attrs


class InboxQuerySerializer(serializers.Serializer):
    user_ref = serializers.CharField(min_length=1, max_length=255, help_text="Your app's id for the signed-in user")
    purpose = Choice(PURPOSES, help_text="Only codes for this purpose", **OPT)


class VerifySerializer(StrictSerializer):
    request_id = serializers.UUIDField(error_messages=UUID_ERRORS, **OPT)
    user_ref = serializers.CharField(min_length=1, max_length=255, **OPT)
    purpose = Choice(PURPOSES, **OPT)
    code = serializers.CharField(min_length=1, max_length=12)
    method = Choice(("otp", "totp"), default="otp")
    client_ip = serializers.IPAddressField(protocol="both", **OPT)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs.get("method", "otp") == "totp":
            if not (attrs.get("user_ref") and attrs.get("purpose")):
                raise serializers.ValidationError("TOTP verification needs user_ref and purpose")
        elif attrs.get("request_id") is None and not (attrs.get("user_ref") and attrs.get("purpose")):
            raise serializers.ValidationError("Give request_id, or user_ref and purpose")
        return attrs


class EnrollmentSerializer(StrictSerializer):
    user_ref = serializers.CharField(min_length=1, max_length=255)
    destination = serializers.CharField(max_length=320, **OPT)


# --- MT Authenticator API ----------------------------------------------------------------------

class DeviceRegisterSerializer(StrictSerializer):
    enrollment_token = serializers.CharField(min_length=10, max_length=100)
    platform = Choice(("android", "ios"))
    push_provider = Choice(("fcm", "apns", "none"), default="fcm")
    push_token = serializers.CharField(max_length=4096, allow_blank=True, **OPT)
    public_key = serializers.CharField(min_length=40, max_length=200)
    device_name = serializers.CharField(max_length=100, allow_blank=True, **OPT)


class DeviceUpdateSerializer(StrictSerializer):
    push_token = serializers.CharField(max_length=4096, allow_blank=True, **OPT)
    push_provider = Choice(("fcm", "apns", "none"), **OPT)
    device_name = serializers.CharField(max_length=100, allow_blank=True, **OPT)


# --- Admin API ---------------------------------------------------------------------------------

class AdminLoginSerializer(StrictSerializer):
    email = serializers.CharField(min_length=3, max_length=320)
    # Passwords are compared exactly as typed: no trimming.
    password = serializers.CharField(min_length=1, max_length=200, trim_whitespace=False)


class AdminVerifySerializer(StrictSerializer):
    challenge = serializers.CharField(min_length=10, max_length=100)
    code = serializers.CharField(min_length=1, max_length=12)
    method = Choice(("otp", "totp"), default="otp")


class AdminResendSerializer(StrictSerializer):
    challenge = serializers.CharField(min_length=10, max_length=100)
    channel = Choice(("push", "email"), **OPT)


class AppCreateSerializer(StrictSerializer):
    name = serializers.CharField(min_length=2, max_length=100)
    slug = serializers.CharField(min_length=3, max_length=50)
    allowed_channels = serializers.ListField(child=Choice(CHANNELS), default=lambda: ["push", "email"])
    allowed_purposes = serializers.ListField(
        child=Choice(PURPOSES), default=lambda: ["login", "signup", "password_reset", "payment"]
    )
    totp_enabled = serializers.BooleanField(default=False)
    rate_limit_per_hour = serializers.IntegerField(min_value=1, max_value=1_000_000, default=1000)


class AppUpdateSerializer(StrictSerializer):
    name = serializers.CharField(min_length=2, max_length=100, **OPT)
    allowed_channels = serializers.ListField(child=Choice(CHANNELS), **OPT)
    allowed_purposes = serializers.ListField(child=Choice(PURPOSES), **OPT)
    totp_enabled = serializers.BooleanField(**OPT)
    rate_limit_per_hour = serializers.IntegerField(min_value=1, max_value=1_000_000, **OPT)
    status = Choice(("active", "suspended"), **OPT)


class RotateKeySerializer(StrictSerializer):
    grace_minutes = serializers.IntegerField(min_value=0, max_value=7 * 24 * 60, default=0)


class RuleSerializer(StrictSerializer):
    ttl_seconds = serializers.IntegerField(min_value=1)
    max_attempts = serializers.IntegerField(min_value=1)
    resend_wait_seconds = serializers.IntegerField(min_value=0)
    max_per_hour = serializers.IntegerField(min_value=1)


class UnlockSerializer(StrictSerializer):
    app_id = serializers.UUIDField(error_messages=UUID_ERRORS)
    purpose = Choice(PURPOSES)
    user_ref = serializers.CharField(min_length=1, max_length=255)


class StatsQuerySerializer(serializers.Serializer):
    hours = serializers.IntegerField(min_value=1, max_value=24 * 90, default=24)
    app_id = serializers.UUIDField(error_messages=UUID_ERRORS, **OPT)
    tz_offset = serializers.IntegerField(
        min_value=-14 * 60, max_value=14 * 60, default=0, help_text="Viewer's minutes east of UTC, for local buckets"
    )


class RequestsQuerySerializer(serializers.Serializer):
    app_id = serializers.UUIDField(error_messages=UUID_ERRORS, **OPT)
    status = serializers.CharField(max_length=16, **OPT)
    purpose = serializers.CharField(max_length=32, **OPT)
    channel = serializers.CharField(max_length=16, **OPT)
    user_ref = serializers.CharField(max_length=255, **OPT)
    before = serializers.DateTimeField(**OPT)
    limit = serializers.IntegerField(min_value=1, max_value=200, default=50)


class DevicesQuerySerializer(serializers.Serializer):
    app_id = serializers.UUIDField(error_messages=UUID_ERRORS, **OPT)
    user_ref = serializers.CharField(max_length=255, **OPT)
    status = Choice(("active", "revoked"), **OPT)
    limit = serializers.IntegerField(min_value=1, max_value=500, default=100)


class AlertsQuerySerializer(serializers.Serializer):
    include_acknowledged = serializers.BooleanField(default=False)
