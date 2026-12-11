"""Push adapter: wakes the MT Authenticator app. The push carries no code.

Android devices register FCM tokens; iOS devices register APNs tokens (or FCM tokens if the
app uses the Firebase SDK). FCM uses the HTTP v1 API with a service-account OAuth token;
APNs uses HTTP/2 with a token-based (.p8) JWT.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Protocol

import httpx
import jwt
from django.conf import settings

from . import templates
from .base import ChannelAdapter, DeliveryError, DeliveryResult, OutboundMessage

log = logging.getLogger(__name__)


class PushProvider(Protocol):
    name: str

    def send(self, token: str, title: str, body: str, data: dict[str, str], ttl: int) -> str: ...


class LogPushProvider:
    """Development provider: records that a push would be sent. The device fetches by polling."""

    name = "log"

    def send(self, token: str, title: str, body: str, data: dict[str, str], ttl: int) -> str:
        log.info("push (log mode) to device %s: %s", data.get("device_id"), body)
        return f"log-{data.get('request_id')}-{data.get('device_id')}"


_fcm_token_cache: dict[str, tuple[str, float]] = {}
_fcm_token_lock = threading.Lock()


class FcmProvider:
    name = "fcm"
    SCOPE = "https://www.googleapis.com/auth/firebase.messaging"

    def __init__(self, service_account: dict[str, Any], project_id: str | None, http: httpx.Client) -> None:
        for field in ("client_email", "private_key"):
            if field not in service_account:
                raise ValueError(f"FCM service account JSON is missing '{field}'")
        self._sa = service_account
        self._project_id = project_id or service_account.get("project_id")
        if not self._project_id:
            raise ValueError("FCM_PROJECT_ID is required")
        self._http = http

    def _access_token(self) -> str:
        with _fcm_token_lock:
            cached = _fcm_token_cache.get(self._sa["client_email"])
            if cached and cached[1] - 60 > time.time():
                return cached[0]
            token_uri = self._sa.get("token_uri", "https://oauth2.googleapis.com/token")
            now = int(time.time())
            assertion = jwt.encode(
                {"iss": self._sa["client_email"], "scope": self.SCOPE, "aud": token_uri, "iat": now, "exp": now + 3600},
                self._sa["private_key"],
                algorithm="RS256",
                headers={"kid": self._sa.get("private_key_id", "")},
            )
            try:
                resp = self._http.post(
                    token_uri,
                    data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
                )
            except httpx.HTTPError as exc:
                raise DeliveryError(f"FCM auth unreachable: {type(exc).__name__}") from exc
            if resp.status_code != 200:
                raise DeliveryError(f"FCM auth failed ({resp.status_code})")
            payload = resp.json()
            _fcm_token_cache[self._sa["client_email"]] = (payload["access_token"], now + int(payload.get("expires_in", 3600)))
            return payload["access_token"]

    def send(self, token: str, title: str, body: str, data: dict[str, str], ttl: int) -> str:
        message = {
            "token": token,
            "notification": {"title": title, "body": body},
            "data": data,
            "android": {"priority": "HIGH", "ttl": f"{ttl}s", "notification": {"channel_id": "otp"}},
            "apns": {
                "headers": {"apns-priority": "10", "apns-expiration": str(int(time.time()) + ttl)},
                "payload": {"aps": {"content-available": 1, "sound": "default", "thread-id": "otp"}},
            },
        }
        access_token = self._access_token()
        try:
            resp = self._http.post(
                f"https://fcm.googleapis.com/v1/projects/{self._project_id}/messages:send",
                json={"message": message},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.HTTPError as exc:
            raise DeliveryError(f"FCM unreachable: {type(exc).__name__}") from exc
        if resp.status_code == 200:
            return str(resp.json().get("name", ""))
        text = resp.text
        if resp.status_code == 404 or "UNREGISTERED" in text:
            raise DeliveryError("push token is no longer registered", permanent=True, invalid_target=True)
        if resp.status_code == 400 and "registration token" in text.lower():
            raise DeliveryError("push token is invalid", permanent=True, invalid_target=True)
        raise DeliveryError(f"FCM returned {resp.status_code}")


class ApnsProvider:
    name = "apns"

    def __init__(self, *, key_id: str, team_id: str, bundle_id: str, private_key: str, sandbox: bool) -> None:
        self._key_id = key_id
        self._team_id = team_id
        self._bundle_id = bundle_id
        self._private_key = private_key
        self._host = "https://api.sandbox.push.apple.com" if sandbox else "https://api.push.apple.com"
        self._jwt: tuple[str, float] | None = None
        self._lock = threading.Lock()
        self._http = httpx.Client(http2=True, timeout=10.0)

    def _bearer(self) -> str:
        with self._lock:
            if self._jwt and self._jwt[1] > time.time():
                return self._jwt[0]
            token = jwt.encode(
                {"iss": self._team_id, "iat": int(time.time())},
                self._private_key,
                algorithm="ES256",
                headers={"kid": self._key_id},
            )
            self._jwt = (token, time.time() + 50 * 60)  # Apple accepts tokens up to 60 minutes old
            return token

    def send(self, token: str, title: str, body: str, data: dict[str, str], ttl: int) -> str:
        payload = {
            "aps": {"alert": {"title": title, "body": body}, "sound": "default", "content-available": 1, "thread-id": "otp"},
            **data,
        }
        try:
            resp = self._http.post(
                f"{self._host}/3/device/{token}",
                content=json.dumps(payload),
                headers={
                    "authorization": f"bearer {self._bearer()}",
                    "apns-topic": self._bundle_id,
                    "apns-push-type": "alert",
                    "apns-priority": "10",
                    "apns-expiration": str(int(time.time()) + ttl),
                },
            )
        except httpx.HTTPError as exc:
            raise DeliveryError(f"APNs unreachable: {type(exc).__name__}") from exc
        if resp.status_code == 200:
            return resp.headers.get("apns-id", "")
        reason = ""
        try:
            reason = resp.json().get("reason", "")
        except ValueError:
            pass
        if resp.status_code == 410 or reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"):
            raise DeliveryError(f"APNs rejected the token ({reason or resp.status_code})", permanent=True, invalid_target=True)
        raise DeliveryError(f"APNs returned {resp.status_code} {reason}".strip())

    def close(self) -> None:
        self._http.close()


class PushAdapter(ChannelAdapter):
    channel = "push"

    def __init__(self, providers: dict[str, PushProvider], *, log_mode: bool, http: httpx.Client | None = None) -> None:
        self.provider = "log" if log_mode else "+".join(sorted(providers)) or "none"
        self._providers = providers
        self._log_mode = log_mode
        self._log = LogPushProvider()
        self._http = http

    def deliver(self, message: OutboundMessage) -> DeliveryResult:
        if message.code is not None:
            raise AssertionError("push messages must never carry the code")
        data = {"type": "otp", "request_id": message.request_id, "device_id": message.device_id or ""}
        title, body = templates.PUSH_TITLE, templates.push_body(message)
        if self._log_mode:
            ref = self._log.send(message.to, title, body, data, message.expires_in)
            return DeliveryResult(provider="log", provider_ref=ref)
        provider = self._providers.get(message.push_provider or "")
        if provider is None:
            raise DeliveryError(f"push provider '{message.push_provider}' is not configured")
        if not message.to:
            raise DeliveryError("device has no push token", invalid_target=True)
        ref = provider.send(message.to, title, body, data, message.expires_in)
        return DeliveryResult(provider=provider.name, provider_ref=ref)

    def close(self) -> None:
        for provider in self._providers.values():
            close = getattr(provider, "close", None)
            if close:
                close()
        if self._http is not None:
            self._http.close()


def read_secret(inline: str | None, path: str | None, setting: str) -> str | None:
    """An inline secret wins; otherwise read the file. Empty values count as unset."""
    if inline is not None and inline.strip():
        return inline
    if path:
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(f"{setting}={path} can't be read ({exc.strerror}). Mount the file or clear the setting.") from exc
    return None


def build_push_adapter() -> PushAdapter | None:
    if settings.PUSH_MODE == "disabled":
        return None
    if settings.PUSH_MODE == "log":
        return PushAdapter({}, log_mode=True)
    providers: dict[str, PushProvider] = {}
    http = httpx.Client(timeout=10.0)
    sa_raw = read_secret(settings.FCM_SERVICE_ACCOUNT_JSON, settings.FCM_SERVICE_ACCOUNT_FILE, "FCM_SERVICE_ACCOUNT_FILE")
    if sa_raw:
        providers["fcm"] = FcmProvider(json.loads(sa_raw), settings.FCM_PROJECT_ID, http)
    apns_key = read_secret(settings.APNS_PRIVATE_KEY, settings.APNS_PRIVATE_KEY_FILE, "APNS_PRIVATE_KEY_FILE")
    if apns_key and settings.APNS_KEY_ID and settings.APNS_TEAM_ID and settings.APNS_BUNDLE_ID:
        providers["apns"] = ApnsProvider(
            key_id=settings.APNS_KEY_ID,
            team_id=settings.APNS_TEAM_ID,
            bundle_id=settings.APNS_BUNDLE_ID,
            private_key=apns_key,
            sandbox=settings.APNS_USE_SANDBOX,
        )
    if not providers:
        log.warning("PUSH_MODE=live but neither FCM nor APNs is configured; push is disabled")
        http.close()
        return None
    return PushAdapter(providers, log_mode=False, http=http)
