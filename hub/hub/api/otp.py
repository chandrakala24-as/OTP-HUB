"""Company app API: send, verify, status, app inbox (+ device enrollment for the QR code)."""

from __future__ import annotations

import time
import uuid

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from ..errors import HubError
from ..services.devices import create_enrollment
from ..services.inbox import inbox_codes
from ..services.otp import safe_record_verify_outcome, get_status, send_otp, verify_otp
from .common import API_KEY, AfterResponse, caller_ip, doc, parse_body, parse_query, require_app
from .serializers import EnrollmentSerializer, InboxQuerySerializer, SendSerializer, VerifySerializer

TAG = "Company apps"


@doc(TAG, summary="Create and deliver a code", request=SendSerializer, auth=API_KEY)
@api_view(["POST"])
def send(request: Request) -> Response:
    app = require_app(request)
    body = parse_body(SendSerializer, request)
    result = send_otp(
        app,
        user_ref=body["user_ref"],
        destination=body.get("destination"),
        purpose=body["purpose"],
        channel=body.get("channel"),
        ip=caller_ip(request),
        client_ip=body.get("client_ip"),
        message=body.get("message"),
    )
    return Response(result.as_dict())


@doc(
    TAG,
    summary="Codes waiting in your app's OTP section (channel 'app')",
    description=(
        "Returns the live codes sent with channel `app` to one user of your app. "
        "Call it from your server only, for the user who is signed in, and show the codes to that user. "
        "A code leaves the inbox when it is verified, replaced, locked out or expired."
    ),
    parameters=[
        OpenApiParameter("user_ref", OpenApiTypes.STR, required=True, description="Your app's id for the signed-in user"),
        OpenApiParameter("purpose", OpenApiTypes.STR, description="Only codes for this purpose"),
    ],
    auth=API_KEY,
)
@api_view(["GET"])
def inbox(request: Request) -> Response:
    app = require_app(request)
    query = parse_query(InboxQuerySerializer, request)
    if "app" not in app.allowed_channels:
        raise HubError(403, "channel_not_allowed", "This app may not use the 'app' channel")
    codes = inbox_codes(app, query["user_ref"], query.get("purpose"))
    return Response({"codes": codes, "server_time": int(time.time())})


@doc(
    TAG,
    summary="Check a code",
    description="The same `invalid` reason is returned whether or not the user exists.",
    request=VerifySerializer,
    auth=API_KEY,
)
@api_view(["POST"])
def verify(request: Request) -> Response:
    app = require_app(request)
    body = parse_body(VerifySerializer, request)
    client_ip = body.get("client_ip")
    request_id = body.get("request_id")
    outcome = verify_otp(
        app,
        code=body["code"],
        request_id=str(request_id) if request_id else None,
        user_ref=body.get("user_ref"),
        purpose=body.get("purpose"),
        method=body.get("method", "otp"),
        ip=caller_ip(request),
        client_ip=client_ip,
    )
    # Logged after the response is sent, so known and unknown users take the same time to answer.
    ip = client_ip or caller_ip(request)
    after = (lambda: safe_record_verify_outcome(outcome, ip)) if outcome.audit_request_id else None
    return AfterResponse(outcome.response(), after=after)


@doc(TAG, summary="Delivery and verification status", auth=API_KEY)
@api_view(["GET"])
def status(request: Request, request_id: str) -> Response:
    app = require_app(request)
    try:
        uuid.UUID(request_id)
    except ValueError as exc:
        raise HubError(404, "not_found", "No such request for this app") from exc
    return Response(get_status(app, request_id))


@doc(
    TAG,
    summary="Start linking a user's MT Authenticator (show the URI as a QR code)",
    request=EnrollmentSerializer,
    auth=API_KEY,
)
@api_view(["POST"])
def enrollment(request: Request) -> Response:
    app = require_app(request)
    body = parse_body(EnrollmentSerializer, request)
    return Response(create_enrollment(app, body["user_ref"], body.get("destination")))
