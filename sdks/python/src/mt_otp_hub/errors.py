"""Errors raised by the client. Every one carries the hub's error `code` and HTTP `status`."""

from __future__ import annotations

from typing import Any


class OtpHubError(Exception):
    """Base class. `code` is the hub's machine-readable error code, e.g. "resend_cooldown"."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str = "error",
        retry_after: int | None = None,
        fields: list[dict[str, str]] | None = None,
        body: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.retry_after = retry_after
        self.fields = fields or []
        self.body = body or {}

    def __repr__(self) -> str:
        return f"{type(self).__name__}(status={self.status}, code={self.code!r}, message={self.message!r})"


class AuthenticationError(OtpHubError):
    """401: missing or wrong API key."""


class PermissionDeniedError(OtpHubError):
    """403: the app is suspended, or this channel/purpose isn't allowed for it."""


class NotFoundError(OtpHubError):
    """404: no such request for this app (or unknown purpose)."""


class ConflictError(OtpHubError):
    """409: e.g. the user already has the maximum number of linked phones."""


class InvalidRequestError(OtpHubError):
    """400/422: the request was rejected, e.g. a bad destination, or no linked phone for push.
    `fields` lists which fields were wrong (never their values)."""


class RateLimitedError(OtpHubError):
    """429: too many sends, wait before resending, or the user is locked out.
    `code` is "rate_limited", "resend_cooldown" or "locked"; wait `retry_after` seconds."""


class ServiceUnavailableError(OtpHubError):
    """503, other 5xx, or the hub could not be reached. Safe to show "try again shortly"."""


_BY_STATUS: dict[int, type[OtpHubError]] = {
    400: InvalidRequestError,
    401: AuthenticationError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    422: InvalidRequestError,
    429: RateLimitedError,
}


def error_from_response(status: int, body: Any, retry_after_header: str | None) -> OtpHubError:
    err = body.get("error", {}) if isinstance(body, dict) else {}
    retry_after = err.get("retry_after")
    if retry_after is None and retry_after_header and retry_after_header.isdigit():
        retry_after = int(retry_after_header)
    cls = _BY_STATUS.get(status, ServiceUnavailableError if status >= 500 else OtpHubError)
    return cls(
        err.get("message") or f"The hub answered {status}",
        status=status,
        code=err.get("code", "error"),
        retry_after=retry_after,
        fields=err.get("fields"),
        body=body if isinstance(body, dict) else None,
    )
