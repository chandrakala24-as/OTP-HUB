"""Uniform JSON errors. Error responses never echo request input (codes or keys).

Every error has the same shape as the first hub's:
    {"error": {"code": "resend_cooldown", "message": "...", "retry_after": 42}}
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404, HttpRequest, JsonResponse
from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.settings import api_settings

_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    415: "unsupported_media_type",
    429: "rate_limited",
}


class HubError(exceptions.APIException):
    """An error with a stable code that company apps and the dashboard can act on."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retry_after: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail=message, code=code)
        self.status_code = status
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.extra = extra or {}


def error_body(code: str, message: str, **extra: Any) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    error.update({k: v for k, v in extra.items() if v is not None})
    return {"error": error}


def validation_fields(detail: Any, prefix: str = "") -> list[dict[str, str]]:
    """Flatten DRF's nested error detail into [{"field": "a.b", "problem": "..."}]."""
    out: list[dict[str, str]] = []
    if isinstance(detail, dict):
        for key, value in detail.items():
            name = "" if key == api_settings.NON_FIELD_ERRORS_KEY else str(key)
            joined = f"{prefix}.{name}" if prefix and name else (prefix or name)
            out.extend(validation_fields(value, joined))
    elif isinstance(detail, list):
        if all(isinstance(item, str) for item in detail):  # ErrorDetail is a str
            out.extend({"field": prefix, "problem": str(item)} for item in detail)
        else:
            for index, item in enumerate(detail):
                out.extend(validation_fields(item, f"{prefix}.{index}" if prefix else str(index)))
    else:
        out.append({"field": prefix, "problem": str(detail)})
    return out


def invalid(fields: list[dict[str, str]]) -> HubError:
    return HubError(422, "validation_error", "The request is not valid.", extra={"fields": fields})


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """DRF exception handler: every error leaves the hub in the same JSON shape."""
    if isinstance(exc, exceptions.ValidationError):
        exc = invalid(validation_fields(exc.detail))
    elif isinstance(exc, exceptions.ParseError):
        exc = invalid([{"field": "body", "problem": "The body is not valid JSON"}])
    elif isinstance(exc, Http404):
        exc = HubError(404, "not_found", "Not found")
    elif isinstance(exc, DjangoPermissionDenied):
        exc = HubError(403, "forbidden", "Forbidden")

    if isinstance(exc, HubError):
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        return Response(
            error_body(exc.code, exc.message, retry_after=exc.retry_after, **exc.extra),
            status=exc.status_code,
            headers=headers,
        )
    if isinstance(exc, exceptions.APIException):
        message = exc.detail if isinstance(exc.detail, str) else "The request failed"
        headers: dict[str, str] = {}
        if getattr(exc, "auth_header", None):
            headers["WWW-Authenticate"] = exc.auth_header  # type: ignore[attr-defined]
        wait = getattr(exc, "wait", None)
        if wait:
            headers["Retry-After"] = str(int(wait))
        return Response(error_body(_CODES.get(exc.status_code, "error"), str(message)), status=exc.status_code, headers=headers or None)
    return None  # not an API error: Django answers 500 with json_server_error


# --- Django-level handlers (no URL matched, bad Host header, crashes) -----------------------------

def _json(status: int, code: str, message: str) -> JsonResponse:
    return JsonResponse(error_body(code, message), status=status)


def json_bad_request(request: HttpRequest, exception: Exception | None = None) -> JsonResponse:
    return _json(400, "bad_request", "Bad request")


def json_forbidden(request: HttpRequest, exception: Exception | None = None) -> JsonResponse:
    return _json(403, "forbidden", "Forbidden")


def json_not_found(request: HttpRequest, exception: Exception | None = None) -> JsonResponse:
    return _json(404, "not_found", "Not found")


def json_server_error(request: HttpRequest) -> JsonResponse:
    return _json(500, "internal_error", "Something went wrong on the hub. Try again.")
