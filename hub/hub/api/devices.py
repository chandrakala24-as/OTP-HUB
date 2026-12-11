"""MT Authenticator API. Every request is signed with the device's private key."""

from __future__ import annotations

import time

from django.conf import settings
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from ..errors import HubError
from ..services import devices as device_service
from ..services.devices import signed_headers
from ..services.ratelimit import enforce_ip_limit
from .common import (
    CSRF_HEADER_VALUE,
    DEVICE_SIGNATURE,
    caller_ip,
    doc,
    no_content,
    optional_admin,
    parse_body,
    path_uuid,
    require_device,
)
from .serializers import DeviceRegisterSerializer, DeviceUpdateSerializer

TAG = "MT Authenticator"


def _device_ip_limit(request: Request) -> None:
    enforce_ip_limit("dip", caller_ip(request), settings.RL_DEVICE_IP_PER_HOUR)


@doc(TAG, summary="Register public key and push token", request=DeviceRegisterSerializer, auth=DEVICE_SIGNATURE)
@api_view(["POST"])
def register(request: Request) -> Response:
    headers = signed_headers(request.META)
    raw = request._request.body  # the signed bytes, read before parsing
    body = parse_body(DeviceRegisterSerializer, request)
    enforce_ip_limit("dreg", caller_ip(request), settings.RL_DEVICE_REGISTER_IP_PER_HOUR)
    result = device_service.register_device(
        enrollment_token=body["enrollment_token"],
        platform=body["platform"],
        push_provider=body.get("push_provider", "fcm"),
        push_token=body.get("push_token"),
        public_key=body["public_key"],
        device_name=body.get("device_name"),
        method=request.method,
        path=request.path,
        body=raw,
        headers=headers,
    )
    return Response(result, status=201)


@doc(TAG, summary="Fetch codes waiting for this device (sealed to its key)", auth=DEVICE_SIGNATURE)
@api_view(["GET"])
def pending(request: Request) -> Response:
    _device_ip_limit(request)
    device = require_device(request)
    return Response({"codes": device_service.pending_codes(device), "server_time": int(time.time())})


@doc(TAG, summary="Confirm the code was received", responses={204: None}, auth=DEVICE_SIGNATURE)
@api_view(["POST"])
def ack(request: Request, request_id: str) -> Response:
    _device_ip_limit(request)
    device = require_device(request)
    rid = path_uuid(request_id, "request_id")
    device_service.acknowledge(device, str(rid))
    return no_content()


@doc(
    TAG,
    summary="Update this device's push token or name (PATCH), or remove a phone (DELETE: the device itself, or an admin)",
    request=DeviceUpdateSerializer,
    responses={204: None},
    auth=DEVICE_SIGNATURE,
)
@api_view(["PATCH", "DELETE"])
def device_detail(request: Request, device_id: str) -> Response:
    if request.method == "PATCH":
        return _update(request, device_id)
    return _delete(request, device_id)


def _update(request: Request, device_id: str) -> Response:
    _device_ip_limit(request)
    device = require_device(request)
    target = path_uuid(device_id, "device_id")
    body = parse_body(DeviceUpdateSerializer, request)
    if device.id != target:
        raise HubError(403, "forbidden", "A device can only update itself")
    device_service.update_device(
        device, push_token=body.get("push_token"), push_provider=body.get("push_provider"), name=body.get("device_name")
    )
    return no_content()


def _delete(request: Request, device_id: str) -> Response:
    target = path_uuid(device_id, "device_id")
    if request.META.get("HTTP_X_SIGNATURE"):
        device = require_device(request)
        if device.id != target:
            raise HubError(403, "forbidden", "A device can only remove itself")
    else:
        admin = optional_admin(request)
        if admin is None:
            raise HubError(401, "unauthorized", "Sign the request with the device key, or sign in as an admin")
        if admin.role != "admin" or request.META.get("HTTP_X_REQUESTED_WITH") != CSRF_HEADER_VALUE:
            raise HubError(403, "forbidden", "Admin write access is required")
    if not device_service.revoke_device(target):
        raise HubError(404, "not_found", "Unknown or already removed device")
    return no_content()
