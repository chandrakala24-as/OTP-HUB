"""Test harness: the real Django app over WSGI, a throwaway database, fakeredis, fake channel
adapters and an inline queue that holds delayed jobs until the test runs them."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import fakeredis
import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.cache import cache
from django.core.signals import request_finished, request_started
from django.core.wsgi import get_wsgi_application
from django.db import close_old_connections

from hub.channels import ChannelRegistry, set_channels
from hub.channels.base import ChannelAdapter, DeliveryError, DeliveryResult, OutboundMessage
from hub.crypto import Crypto, b64encode, get_crypto, open_device_seal, reset_crypto, signing_string
from hub.models import AdminUser
from hub.queue import InlineTaskQueue, set_queue
from hub.redisconn import set_redis
from hub.services import registry
from hub.services.admin_auth import hash_password


class FakeAdapter(ChannelAdapter):
    def __init__(self, channel: str) -> None:
        self.channel = channel  # type: ignore[misc]
        self.provider = "fake"
        self.sent: list[OutboundMessage] = []
        self.fail: DeliveryError | None = None

    def deliver(self, message: OutboundMessage) -> DeliveryResult:
        if self.fail is not None:
            raise self.fail
        self.sent.append(message)
        return DeliveryResult(provider="fake", provider_ref=f"{self.channel}-ref-{len(self.sent)}")

    def send_notice(self, to: str, subject: str, text: str) -> None:
        self.sent.append(
            OutboundMessage(request_id="notice", channel="email", to=to, app_name=subject, purpose="login", expires_in=0)
        )

    def last_code(self) -> str:
        assert self.sent, f"nothing was sent on {self.channel}"
        code = self.sent[-1].code
        assert code is not None
        return code


@dataclass
class Device:
    """An MT Authenticator account: its own key pair, signing every request like the phone does."""

    client: httpx.Client
    key: ec.EllipticCurvePrivateKey = field(default_factory=lambda: ec.generate_private_key(ec.SECP256R1()))
    device_id: str | None = None
    totp_sealed: dict[str, Any] | None = None

    @property
    def public_key(self) -> str:
        raw = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        return b64encode(raw)

    def headers(self, method: str, path: str, body: bytes, *, timestamp: int | None = None, nonce: str | None = None) -> dict[str, str]:
        ts = str(timestamp if timestamp is not None else int(time.time()))
        nonce = nonce or secrets.token_hex(8)
        message = signing_string(method, path, ts, nonce, self.device_id, body)
        signature = self.key.sign(message, ec.ECDSA(hashes.SHA256()))
        headers = {"X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": b64encode(signature), "Content-Type": "application/json"}
        if self.device_id:
            headers["X-Device-Id"] = self.device_id
        return headers

    def register(self, token: str, *, push_token: str | None = "push-token-1", platform: str = "android") -> httpx.Response:
        body = json.dumps({
            "enrollment_token": token, "platform": platform, "push_provider": "fcm",
            "push_token": push_token, "public_key": self.public_key, "device_name": "Test phone",
        }).encode()
        resp = self.client.post("/v1/devices/register", content=body, headers=self.headers("POST", "/v1/devices/register", body))
        if resp.status_code == 201:
            self.device_id = resp.json()["device_id"]
            self.totp_sealed = resp.json()["totp"]
        return resp

    def pending(self) -> httpx.Response:
        return self.client.get("/v1/devices/pending", headers=self.headers("GET", "/v1/devices/pending", b""))

    def ack(self, request_id: str) -> httpx.Response:
        path = f"/v1/devices/ack/{request_id}"
        return self.client.post(path, content=b"", headers=self.headers("POST", path, b""))

    def open(self, sealed: dict[str, Any]) -> dict[str, Any]:
        return json.loads(open_device_seal(self.key, sealed))


@dataclass
class Hub:
    client: httpx.Client
    queue: InlineTaskQueue
    redis: fakeredis.FakeRedis
    push: FakeAdapter
    email: FakeAdapter
    sms: FakeAdapter
    whatsapp: FakeAdapter
    wsgi: Any  # the WSGI app, for clients that need their own transport (SDK tests)

    @property
    def crypto(self) -> Crypto:
        return get_crypto()

    def create_app(self, **kwargs: Any) -> tuple[str, str]:
        params: dict[str, Any] = {
            "name": "ERP", "slug": "erp", "allowed_channels": ["push", "email", "sms", "whatsapp"],
            "allowed_purposes": ["login", "signup", "password_reset", "payment"], "totp_enabled": False,
        }
        params.update(kwargs)
        app, key = registry.create_app(**params)
        return str(app.id), key

    def send(self, key: str, **body: Any) -> httpx.Response:
        payload = {"user_ref": "u-1", "destination": "user@example.com", "purpose": "login"}
        payload.update(body)
        return self.client.post("/v1/otp/send", json=payload, headers={"X-API-Key": key})

    def verify(self, key: str, **body: Any) -> httpx.Response:
        return self.client.post("/v1/otp/verify", json=body, headers={"X-API-Key": key})

    def status(self, key: str, request_id: str) -> dict[str, Any]:
        return self.client.get(f"/v1/otp/status/{request_id}", headers={"X-API-Key": key}).json()

    def enroll(self, key: str, user_ref: str = "u-1") -> str:
        resp = self.client.post("/v1/devices/enrollment", json={"user_ref": user_ref}, headers={"X-API-Key": key})
        assert resp.status_code == 200, resp.text
        return resp.json()["enrollment_token"]

    def device(self) -> Device:
        return Device(self.client)

    def clear_cooldown(self, app_id: str, purpose: str = "login", user_ref: str = "u-1") -> None:
        user_key = self.crypto.user_key(app_id, user_ref)
        self.redis.delete(f"otp:{app_id}:{purpose}:{user_key}:cooldown")

    def create_admin(self, email: str = "admin@company.com", password: str = "correct horse battery", role: str = "admin") -> None:
        AdminUser.objects.create(email=email, name="Admin", password_hash=hash_password(password), role=role)


@pytest.fixture(autouse=True)
def fake_redis() -> Iterator[fakeredis.FakeRedis]:
    """Every test gets its own empty Redis, so nothing ever reaches a real server."""
    client = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
    set_redis(client)
    reset_crypto()
    cache.clear()
    yield client
    set_redis(None)
    set_channels(None)
    set_queue(None)
    reset_crypto()
    cache.clear()


@contextmanager
def wsgi_client(app: Any = None) -> Iterator[httpx.Client]:
    """An httpx client that calls the Django app in-process. Like Django's test client, it keeps the
    test's database connection (and its transaction) open across requests instead of closing it
    when each request finishes."""
    request_started.disconnect(close_old_connections)
    request_finished.disconnect(close_old_connections)
    try:
        transport = httpx.WSGITransport(app=app or get_wsgi_application())
        with httpx.Client(transport=transport, base_url="http://hub.test") as client:
            yield client
    finally:
        request_started.connect(close_old_connections)
        request_finished.connect(close_old_connections)


@pytest.fixture
def hub(db: None, fake_redis: fakeredis.FakeRedis) -> Iterator[Hub]:
    adapters = {c: FakeAdapter(c) for c in ("push", "email", "sms", "whatsapp")}
    queue = InlineTaskQueue(run_delayed=False)
    set_channels(ChannelRegistry(dict(adapters)))
    set_queue(queue)
    wsgi = get_wsgi_application()
    with wsgi_client(wsgi) as client:
        yield Hub(client, queue, fake_redis, adapters["push"], adapters["email"], adapters["sms"], adapters["whatsapp"], wsgi)
