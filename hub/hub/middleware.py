"""Security headers on every response, and the caller's real IP address on every request."""

from __future__ import annotations

import ipaddress
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse

# The dashboard's pages: scripts and styles from this origin only (no inline script).
DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    "form-action 'self'"
)
# The API reference (/docs) loads Swagger UI from a CDN; it is the only page that needs one.
DOCS_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://cdn.jsdelivr.net; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)
API_PREFIXES = ("/v1/", "/admin/")


def _valid_ip(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    if value.startswith("[") and "]" in value:  # [IPv6]:port
        value = value[1 : value.index("]")]
    elif value.count(":") == 1:  # IPv4:port
        value = value.split(":", 1)[0]
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def client_ip(request: HttpRequest) -> str | None:
    """The address of whoever called the hub, as far as the configured proxies can be trusted.

    CLIENT_IP_HEADER: a header that a trusted proxy sets (e.g. CF-Connecting-IP).
    TRUSTED_PROXY_COUNT: how many proxies append to X-Forwarded-For in front of the hub; the
    entry the outermost one appended is the client (entries before it can be forged).
    """
    if settings.CLIENT_IP_HEADER:
        header = "HTTP_" + settings.CLIENT_IP_HEADER.upper().replace("-", "_")
        found = _valid_ip(request.META.get(header))
        if found:
            return found
    if settings.TRUSTED_PROXY_COUNT:
        hops = [h.strip() for h in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if h.strip()]
        if len(hops) >= settings.TRUSTED_PROXY_COUNT:
            found = _valid_ip(hops[-settings.TRUSTED_PROXY_COUNT])
            if found:
                return found
    return _valid_ip(request.META.get("REMOTE_ADDR"))


class SecurityHeadersMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.client_ip = client_ip(request)  # type: ignore[attr-defined]
        response = self.get_response(request)
        path = request.path
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if path.startswith(API_PREFIXES):
            response.headers["Cache-Control"] = "no-store"
        elif path in ("/docs", "/openapi.json"):
            response.headers.setdefault("Content-Security-Policy", DOCS_CSP)
        elif path not in ("/healthz", "/readyz"):
            response.headers.setdefault("Content-Security-Policy", DASHBOARD_CSP)
            response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            if not path.startswith("/assets/"):
                response.headers.setdefault("Cache-Control", "no-cache")
        if settings.IS_PRODUCTION and request.is_secure():
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response
