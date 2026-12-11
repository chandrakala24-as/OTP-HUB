"""Clients for the MT OTP Hub company-app API: send, verify, status, enroll_device, app inbox.

    from mt_otp_hub import OtpHub

    hub = OtpHub("https://otp.example.com", api_key="mtk_...")   # or MT_OTP_HUB_URL / MT_OTP_HUB_API_KEY
    sent = hub.send("emp-1042", "priya@example.com", "login", client_ip=request_ip)
    ...
    if hub.verify(code_from_user, request_id=sent.request_id):
        sign_the_user_in()

    # Codes shown in your own app's OTP section instead (channel "app"):
    sent = hub.send_to_app("parent-77", "gate_pass", message="Gate pass for Ravi, out 12 Dec 5 PM")
    for item in hub.inbox("parent-77"):       # from your server, for the signed-in user only
        show(item.code, item.message, item.expires_in)

`AsyncOtpHub` has the same methods as coroutines. Neither retries `send` or `verify` on its own:
a retried send would hit the resend cooldown, and a retried verify would count as an attempt.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from . import __version__
from .errors import OtpHubError, ServiceUnavailableError, error_from_response
from .models import Channel, Enrollment, Inbox, Purpose, SendResult, Status, VerifyResult

DEFAULT_TIMEOUT = 10.0


class _Base:
    def __init__(self, base_url: str | None, api_key: str | None) -> None:
        base_url = base_url or os.environ.get("MT_OTP_HUB_URL")
        api_key = api_key or os.environ.get("MT_OTP_HUB_API_KEY")
        if not base_url:
            raise ValueError("Give base_url, or set MT_OTP_HUB_URL")
        if not api_key:
            raise ValueError("Give api_key, or set MT_OTP_HUB_API_KEY")
        self.base_url = base_url.rstrip("/")
        self._headers = {
            "X-API-Key": api_key,
            "Accept": "application/json",
            "User-Agent": f"mt-otp-hub-python/{__version__}",
        }
        self._key_hint = api_key[:12] + "…"

    def __repr__(self) -> str:  # never print the key
        return f"{type(self).__name__}({self.base_url!r}, api_key={self._key_hint!r})"

    @staticmethod
    def _send_body(
        user_ref: str,
        destination: str | None,
        purpose: Purpose,
        channel: Channel | None,
        client_ip: str | None,
        message: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"user_ref": user_ref, "purpose": purpose}
        if destination:
            body["destination"] = destination
        if channel:
            body["channel"] = channel
        if message:
            body["message"] = message
        if client_ip:
            body["client_ip"] = client_ip
        return body

    @staticmethod
    def _inbox_params(user_ref: str, purpose: Purpose | None) -> dict[str, str]:
        params = {"user_ref": user_ref}
        if purpose:
            params["purpose"] = purpose
        return params

    @staticmethod
    def _verify_body(
        code: str,
        request_id: str | None,
        user_ref: str | None,
        purpose: Purpose | None,
        method: str,
        client_ip: str | None,
    ) -> dict[str, Any]:
        if request_id is None and not (user_ref and purpose):
            raise ValueError("Give request_id, or user_ref and purpose")
        body: dict[str, Any] = {"code": str(code).strip(), "method": method}
        if request_id:
            body["request_id"] = request_id
        if user_ref:
            body["user_ref"] = user_ref
        if purpose:
            body["purpose"] = purpose
        if client_ip:
            body["client_ip"] = client_ip
        return body

    @staticmethod
    def _parse(response: httpx.Response) -> Any:
        try:
            body = response.json()
        except ValueError:
            body = None
        if response.is_success:
            if body is None:
                raise ServiceUnavailableError("The hub sent an unreadable answer", status=response.status_code)
            return body
        raise error_from_response(response.status_code, body, response.headers.get("Retry-After"))


class OtpHub(_Base):
    """Blocking client. Reuse one instance; it keeps connections open. Thread-safe."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(base_url, api_key)
        self._http = httpx.Client(base_url=self.base_url, headers=self._headers, timeout=timeout, transport=transport)

    def _call(
        self, method: str, path: str, json: dict[str, Any] | None = None, params: dict[str, str] | None = None
    ) -> Any:
        try:
            response = self._http.request(method, path, json=json, params=params)
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"Could not reach the OTP hub: {type(exc).__name__}") from exc
        return self._parse(response)

    def send(
        self,
        user_ref: str,
        destination: str,
        purpose: Purpose,
        *,
        channel: Channel | None = None,
        client_ip: str | None = None,
    ) -> SendResult:
        """Create a code and deliver it: push to the MT Authenticator first if the user has one
        linked, otherwise to `destination` (email or phone). `channel` forces one channel, e.g. for
        "Send another way". Pass the end user's `client_ip` so per-IP limits apply to them."""
        return SendResult.from_json(self._call("POST", "/v1/otp/send", self._send_body(user_ref, destination, purpose, channel, client_ip)))

    def send_to_app(
        self, user_ref: str, purpose: Purpose, *, message: str | None = None, client_ip: str | None = None
    ) -> SendResult:
        """Create a code that is shown only in your own app's OTP section (channel "app"); read it
        with `inbox()`. `message` (up to 300 characters) is shown with it, e.g. what is being approved."""
        body = self._send_body(user_ref, None, purpose, "app", client_ip, message)
        return SendResult.from_json(self._call("POST", "/v1/otp/send", body))

    def inbox(self, user_ref: str, purpose: Purpose | None = None) -> Inbox:
        """Live codes sent with `send_to_app` to this user. Call it from your server, only for the
        user who is signed in, and show the codes to that user alone."""
        return Inbox.from_json(self._call("GET", "/v1/otp/inbox", params=self._inbox_params(user_ref, purpose)))

    def verify(
        self,
        code: str,
        *,
        request_id: str | None = None,
        user_ref: str | None = None,
        purpose: Purpose | None = None,
        client_ip: str | None = None,
    ) -> VerifyResult:
        """Check what the user typed. Truthy only when the code is right; it can't be used again."""
        body = self._verify_body(code, request_id, user_ref, purpose, "otp", client_ip)
        return VerifyResult.from_json(self._call("POST", "/v1/otp/verify", body))

    def verify_totp(self, user_ref: str, purpose: Purpose, code: str, *, client_ip: str | None = None) -> VerifyResult:
        """Check an offline code from the MT Authenticator (the app must have TOTP enabled)."""
        body = self._verify_body(code, None, user_ref, purpose, "totp", client_ip)
        return VerifyResult.from_json(self._call("POST", "/v1/otp/verify", body))

    def status(self, request_id: str) -> Status:
        """Where a code is: queued, sent, delivered, verified, failed, expired, locked or replaced."""
        return Status.from_json(self._call("GET", f"/v1/otp/status/{request_id}"))

    def enroll_device(self, user_ref: str, destination: str | None = None) -> Enrollment:
        """Start linking the user's MT Authenticator: show `enrollment_uri` as a QR code."""
        body: dict[str, Any] = {"user_ref": user_ref}
        if destination:
            body["destination"] = destination
        return Enrollment.from_json(self._call("POST", "/v1/devices/enrollment", body))

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "OtpHub":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class AsyncOtpHub(_Base):
    """asyncio client with the same methods as `OtpHub`."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(base_url, api_key)
        self._http = httpx.AsyncClient(base_url=self.base_url, headers=self._headers, timeout=timeout, transport=transport)

    async def _call(
        self, method: str, path: str, json: dict[str, Any] | None = None, params: dict[str, str] | None = None
    ) -> Any:
        try:
            response = await self._http.request(method, path, json=json, params=params)
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"Could not reach the OTP hub: {type(exc).__name__}") from exc
        return self._parse(response)

    async def send(
        self,
        user_ref: str,
        destination: str,
        purpose: Purpose,
        *,
        channel: Channel | None = None,
        client_ip: str | None = None,
    ) -> SendResult:
        body = self._send_body(user_ref, destination, purpose, channel, client_ip)
        return SendResult.from_json(await self._call("POST", "/v1/otp/send", body))

    async def send_to_app(
        self, user_ref: str, purpose: Purpose, *, message: str | None = None, client_ip: str | None = None
    ) -> SendResult:
        body = self._send_body(user_ref, None, purpose, "app", client_ip, message)
        return SendResult.from_json(await self._call("POST", "/v1/otp/send", body))

    async def inbox(self, user_ref: str, purpose: Purpose | None = None) -> Inbox:
        return Inbox.from_json(await self._call("GET", "/v1/otp/inbox", params=self._inbox_params(user_ref, purpose)))

    async def verify(
        self,
        code: str,
        *,
        request_id: str | None = None,
        user_ref: str | None = None,
        purpose: Purpose | None = None,
        client_ip: str | None = None,
    ) -> VerifyResult:
        body = self._verify_body(code, request_id, user_ref, purpose, "otp", client_ip)
        return VerifyResult.from_json(await self._call("POST", "/v1/otp/verify", body))

    async def verify_totp(self, user_ref: str, purpose: Purpose, code: str, *, client_ip: str | None = None) -> VerifyResult:
        body = self._verify_body(code, None, user_ref, purpose, "totp", client_ip)
        return VerifyResult.from_json(await self._call("POST", "/v1/otp/verify", body))

    async def status(self, request_id: str) -> Status:
        return Status.from_json(await self._call("GET", f"/v1/otp/status/{request_id}"))

    async def enroll_device(self, user_ref: str, destination: str | None = None) -> Enrollment:
        body: dict[str, Any] = {"user_ref": user_ref}
        if destination:
            body["destination"] = destination
        return Enrollment.from_json(await self._call("POST", "/v1/devices/enrollment", body))

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncOtpHub":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


__all__ = ["AsyncOtpHub", "OtpHub", "OtpHubError"]
