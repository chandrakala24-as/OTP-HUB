"""The hub API's URLs: the same paths as the first hub, with no trailing slashes."""

from __future__ import annotations

from django.conf import settings
from django.urls import URLPattern, path

from . import admin, devices, health, otp, webhooks

urlpatterns: list[URLPattern] = [
    path("healthz", health.healthz),
    path("readyz", health.readyz),
    # Company apps (X-API-Key)
    path("v1/otp/send", otp.send),
    path("v1/otp/inbox", otp.inbox),
    path("v1/otp/verify", otp.verify),
    path("v1/otp/status/<str:request_id>", otp.status),
    path("v1/devices/enrollment", otp.enrollment),
    # MT Authenticator (signed with the device key)
    path("v1/devices/register", devices.register),
    path("v1/devices/pending", devices.pending),
    path("v1/devices/ack/<str:request_id>", devices.ack),
    path("v1/devices/<str:device_id>", devices.device_detail),
    # Provider delivery callbacks
    path("v1/webhooks/<str:provider>", webhooks.provider_callback),
    # Admin dashboard (session cookie + 2FA)
    path("admin/auth/login", admin.login),
    path("admin/auth/verify", admin.verify),
    path("admin/auth/resend", admin.resend),
    path("admin/auth/logout", admin.logout),
    path("admin/me", admin.me),
    path("admin/me/device-enrollment", admin.enroll_my_device),
    path("admin/me/devices", admin.my_devices),
    path("admin/me/devices/<str:device_id>", admin.remove_my_device),
    path("admin/config", admin.config),
    path("admin/stats", admin.get_stats),
    path("admin/apps", admin.apps),
    path("admin/apps/<str:app_id>", admin.app_detail),
    path("admin/apps/<str:app_id>/rotate-key", admin.rotate_key),
    path("admin/apps/<str:app_id>/rules/<str:purpose>", admin.app_rule),
    path("admin/requests", admin.list_requests),
    path("admin/requests/<str:request_id>", admin.get_request),
    path("admin/blocked", admin.blocked),
    path("admin/blocked/unlock", admin.unlock),
    path("admin/devices", admin.list_devices),
    path("admin/devices/<str:device_id>", admin.remove_device),
    path("admin/alerts", admin.list_alerts),
    path("admin/alerts/<str:alert_id>/ack", admin.ack_alert),
]

if settings.DOCS_ENABLED:
    from drf_spectacular.views import SpectacularJSONAPIView, SpectacularSwaggerView

    urlpatterns += [
        path("openapi.json", SpectacularJSONAPIView.as_view(), name="openapi-schema"),
        path("docs", SpectacularSwaggerView.as_view(url_name="openapi-schema"), name="api-docs"),
    ]
