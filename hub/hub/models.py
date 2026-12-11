"""Supabase (PostgreSQL) tables: everything permanent (apps, users, devices, logs, alerts).

Live codes never touch these tables; they sit in Redis and expire on their own. The audit
tables never hold a code, an API key or a password in clear.
"""

from __future__ import annotations

import uuid

from django.db import models
from django.utils import timezone

ACTIVE_STATUSES = ("pending", "sent", "delivered")
FINAL_STATUSES = ("verified", "failed", "expired", "locked", "cancelled")
EVENT_TYPES = ("requested", "sent", "delivered", "verified", "failed", "expired", "locked")


class ClientApp(models.Model):
    """Client Registry: the apps allowed to use the hub, and what each may do."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, unique=True)
    slug = models.CharField(max_length=50, unique=True)
    api_key_hash = models.CharField(max_length=64, unique=True)
    api_key_prefix = models.CharField(max_length=20)
    previous_api_key_hash = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    previous_api_key_expires_at = models.DateTimeField(null=True, blank=True)
    allowed_channels = models.JSONField(default=list)
    allowed_purposes = models.JSONField(default=list)
    # Per-purpose overrides of the default validity rules (tighten only), e.g.
    # {"login": {"ttl_seconds": 120, "max_attempts": 3, "resend_wait_seconds": 90, "max_per_hour": 4}}
    custom_rules = models.JSONField(default=dict, blank=True)
    totp_enabled = models.BooleanField(default=False)
    rate_limit_per_hour = models.IntegerField(default=1000)
    status = models.CharField(max_length=16, default="active")  # active | suspended
    is_system = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "client_apps"

    def __str__(self) -> str:
        return self.slug


class AppUser(models.Model):
    """A user of one client app. Email and phone: keyed lookup hash + encrypted value."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    app = models.ForeignKey(ClientApp, on_delete=models.CASCADE, related_name="users")
    user_ref = models.CharField(max_length=255)
    email_hash = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    email_enc = models.TextField(null=True, blank=True)
    phone_hash = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    phone_enc = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "users"
        constraints = [models.UniqueConstraint(fields=["app", "user_ref"], name="uq_users_app_user_ref")]


class Device(models.Model):
    """A registered MT Authenticator account (one key pair per app account on a phone)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name="devices")
    platform = models.CharField(max_length=16)  # android | ios
    push_provider = models.CharField(max_length=16, default="fcm")  # fcm | apns | none
    push_token = models.TextField(null=True, blank=True)
    public_key = models.TextField()
    key_algorithm = models.CharField(max_length=32, default="ecdsa-p256-sha256")
    name = models.CharField(max_length=100, null=True, blank=True)
    totp_secret_enc = models.TextField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=16, default="active")  # active | revoked
    created_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "devices"


class OtpRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    app = models.ForeignKey(ClientApp, on_delete=models.CASCADE, related_name="requests")
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name="requests")
    purpose = models.CharField(max_length=32)
    channel_used = models.CharField(max_length=16, null=True, blank=True)
    # pending | sent | delivered | verified | failed | expired | locked | cancelled
    status = models.CharField(max_length=16, default="pending", db_index=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField()
    delivered_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "otp_requests"
        indexes = [
            models.Index(fields=["app", "created_at"], name="ix_otp_requests_app_created"),
            models.Index(fields=["user", "purpose"], name="ix_otp_requests_user_purpose"),
            models.Index(fields=["status", "expires_at"], name="ix_otp_requests_status_expiry"),
        ]


class OtpEvent(models.Model):
    """Audit trail. Never holds a code or an API key."""

    id = models.BigAutoField(primary_key=True)
    request = models.ForeignKey(OtpRequest, on_delete=models.CASCADE, related_name="events")
    # requested | sent | delivered | verified | failed | expired | locked
    event = models.CharField(max_length=16)
    channel = models.CharField(max_length=16, null=True, blank=True)
    ip = models.CharField(max_length=45, null=True, blank=True)
    provider_ref = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    detail = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "otp_events"


class AdminUser(models.Model):
    """People who sign in to the admin dashboard (password + a code from the hub itself)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.CharField(max_length=320, unique=True)
    name = models.CharField(max_length=100)
    password_hash = models.TextField()
    role = models.CharField(max_length=16, default="admin")  # admin | viewer
    status = models.CharField(max_length=16, default="active")  # active | disabled
    created_at = models.DateTimeField(default=timezone.now)
    last_login_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "admin_users"


class Alert(models.Model):
    id = models.BigAutoField(primary_key=True)
    kind = models.CharField(max_length=32)  # send_spike | failure_spike | lockout_spike
    app = models.ForeignKey(ClientApp, on_delete=models.CASCADE, null=True, blank=True, related_name="alerts")
    message = models.TextField()
    data = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.CharField(max_length=320, null=True, blank=True)

    class Meta:
        db_table = "alerts"
