"""What every view needs: who is calling (company app, phone, admin), validated input, responses."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response

from ..errors import HubError, invalid, validation_fields
from ..models import AdminUser, ClientApp, Device
from ..services.admin_auth import SESSION_KEY
from ..services.devices import authenticate_device, signed_headers
from ..services.registry import authenticate_api_key

log = logging.getLogger(__name__)

CSRF_HEADER_VALUE = "mt-otp-dashboard"  # X-Requested-With on every dashboard write
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def caller_ip(request: Request) -> str | None:
    """The caller's address as worked out by the middleware (see TRUSTED_PROXY_COUNT)."""
    return getattr(request._request, "client_ip", None) or request.META.get("REMOTE_ADDR")


# --- Who is calling ------------------------------------------------------------------------------

def require_app(request: Request) -> ClientApp:
    """Accept requests only from registered company apps (key sent in X-API-Key, stored hashed)."""
    api_key = request.META.get("HTTP_X_API_KEY")
    if not api_key:
        raise HubError(401, "missing_api_key", "Send your API key in the X-API-Key header")
    app = authenticate_api_key(api_key)
    if app is None or app.is_system:
        raise HubError(401, "invalid_api_key", "The API key is not valid")
    if app.status != "active":
        raise HubError(403, "app_suspended", "This app is suspended")
    return app


def require_device(request: Request) -> Device:
    """A request from the MT Authenticator, signed with the device's private key."""
    headers = signed_headers(request.META)
    body = request._request.body  # the raw bytes that were signed (read before any parsing)
    return authenticate_device(method=request.method, path=request.path, body=body, headers=headers)


def optional_admin(request: Request) -> AdminUser | None:
    admin_id = request.session.get(SESSION_KEY)
    if not admin_id:
        return None
    try:
        admin = AdminUser.objects.filter(pk=uuid.UUID(str(admin_id))).first()
    except ValueError:
        return None
    if admin is None or admin.status != "active":
        return None
    return admin


def require_admin(request: Request) -> AdminUser:
    admin = optional_admin(request)
    if admin is None:
        raise HubError(401, "not_signed_in", "Sign in to the admin dashboard")
    if request.method not in SAFE_METHODS and request.META.get("HTTP_X_REQUESTED_WITH") != CSRF_HEADER_VALUE:
        raise HubError(403, "csrf", "Missing X-Requested-With header")
    return admin


def require_admin_writer(request: Request) -> AdminUser:
    admin = require_admin(request)
    if admin.role != "admin":
        raise HubError(403, "read_only", "Your account can view but not change settings")
    return admin


# --- Input ---------------------------------------------------------------------------------------

def parse_body(serializer_class: type[serializers.Serializer], request: Request) -> dict[str, Any]:
    serializer = serializer_class(data=request.data)
    if not serializer.is_valid():
        raise invalid(validation_fields(serializer.errors))
    return dict(serializer.validated_data)


def parse_query(serializer_class: type[serializers.Serializer], request: Request) -> dict[str, Any]:
    serializer = serializer_class(data=request.query_params)
    if not serializer.is_valid():
        raise invalid(validation_fields(serializer.errors, "query"))
    return dict(serializer.validated_data)


def path_uuid(value: str, name: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise invalid([{"field": f"path.{name}", "problem": "Must be a valid UUID."}]) from exc


def path_int(value: str, name: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise invalid([{"field": f"path.{name}", "problem": "Must be a whole number."}]) from exc


# --- Output --------------------------------------------------------------------------------------

def no_content() -> Response:
    return Response(status=204)


class AfterResponse(Response):
    """A response that runs a task once it has been sent (FastAPI's BackgroundTasks in the first hub).

    The WSGI server calls close() after the last byte, so the caller never waits for the task.
    """

    def __init__(self, data: Any = None, *, after: Callable[[], None] | None = None, **kwargs: Any) -> None:
        super().__init__(data, **kwargs)
        self._after = after

    def close(self) -> None:
        after, self._after = self._after, None
        try:
            if after is not None:
                after()
        except Exception:  # noqa: BLE001 - the response is already out
            log.exception("task after the response failed")
        finally:
            super().close()


# --- API reference (/docs) ------------------------------------------------------------------------

API_KEY = [{"ApiKeyAuth": []}]
DEVICE_SIGNATURE = [{"DeviceSignature": []}]
ADMIN_SESSION = [{"AdminSession": []}]


def doc(tag: str, **kwargs: Any) -> Callable[[Any], Any]:
    """Describe a view for the OpenAPI schema (drf-spectacular)."""
    kwargs.setdefault("responses", {200: OpenApiTypes.OBJECT})
    return extend_schema(tags=[tag], **kwargs)
