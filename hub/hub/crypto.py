"""Cryptographic building blocks.

- Codes come from `secrets` and only HMAC(pepper, request_id:code) is stored; checks use
  `hmac.compare_digest`.
- API keys are stored as SHA-256 hashes (they carry 256 bits of randomness).
- Phone numbers and emails are stored as an HMAC lookup hash plus an AES-256-GCM ciphertext.
- Codes are sealed to a device with ECDH(P-256) + HKDF-SHA256 + AES-256-GCM, so only that
  phone can read them; push notifications carry no code at all.
- Device requests are signed with ECDSA P-256 / SHA-256 by a key that never leaves the phone.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .rules import CODE_LENGTH

DEVICE_SEAL_INFO = b"mt-otp-hub/v1/device-seal"
DEVICE_SEAL_ALG = "ECDH-P256+HKDF-SHA256+A256GCM"
DEVICE_KEY_ALG = "ecdsa-p256-sha256"
SIGNATURE_PREAMBLE = "MT-OTP-DEVICE-V1"


# --- encoding helpers -----------------------------------------------------------------------

def b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64decode(data: str) -> bytes:
    """Decode standard or URL-safe base64, with or without padding."""
    cleaned = data.strip().replace("-", "+").replace("_", "/")
    cleaned += "=" * (-len(cleaned) % 4)
    return base64.b64decode(cleaned, validate=True)


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


# --- OTP codes ----------------------------------------------------------------------------

def generate_code(length: int = CODE_LENGTH) -> str:
    """A 6-digit code from the OS CSPRNG (never `random`)."""
    return f"{secrets.randbelow(10**length):0{length}d}"


def hash_code(pepper: bytes, request_id: str, code: str) -> str:
    """HMAC of the code bound to its request, so a hash is useless for any other request."""
    return hmac.new(pepper, f"{request_id}:{code}".encode(), hashlib.sha256).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


# --- API keys -----------------------------------------------------------------------------

@dataclass(frozen=True)
class NewApiKey:
    plaintext: str  # shown once, never stored
    prefix: str  # stored for display, e.g. "mtk_1a2b3c4d"
    hash: str  # stored


def generate_api_key() -> NewApiKey:
    prefix = f"mtk_{secrets.token_hex(4)}"
    plaintext = f"{prefix}_{secrets.token_urlsafe(32)}"
    return NewApiKey(plaintext=plaintext, prefix=prefix, hash=hash_api_key(plaintext))


def hash_api_key(key: str) -> str:
    return sha256_hex(key.strip())


# --- Keyed hashing and encryption at rest -------------------------------------------------

class Crypto:
    """Holds the server-side secrets and exposes the operations the services need."""

    def __init__(self, *, pepper: str, encryption_key_b64: str, lookup_key: str) -> None:
        self.pepper = pepper.encode()
        key = b64decode(encryption_key_b64)
        if len(key) != 32:
            raise ValueError("ENCRYPTION_KEY must be 32 bytes, base64-encoded")
        self._aead = AESGCM(key)
        self._lookup_key = lookup_key.encode()

    # Keyed lookup hash: lets us find a phone/email without storing it in clear.
    def lookup_hash(self, namespace: str, value: str) -> str:
        return hmac.new(self._lookup_key, f"{namespace}:{value}".encode(), hashlib.sha256).hexdigest()

    def user_key(self, app_id: str, user_ref: str) -> str:
        """Stable, non-reversible id for (app, user_ref) used in Redis keys.

        It is derived, not looked up, so verify behaves the same for known and unknown users.
        """
        return self.lookup_hash("user", f"{app_id}:{user_ref}")[:32]

    def encrypt(self, plaintext: str, *, context: str) -> str:
        nonce = os.urandom(12)
        ct = self._aead.encrypt(nonce, plaintext.encode(), context.encode())
        return "v1." + b64encode(nonce + ct)

    def decrypt(self, token: str, *, context: str) -> str:
        if not token.startswith("v1."):
            raise ValueError("unknown ciphertext version")
        raw = b64decode(token[3:])
        try:
            return self._aead.decrypt(raw[:12], raw[12:], context.encode()).decode()
        except InvalidTag as exc:  # wrong key or tampered data
            raise ValueError("ciphertext failed authentication") from exc

    def hash_code(self, request_id: str, code: str) -> str:
        return hash_code(self.pepper, request_id, code)


_crypto: Crypto | None = None


def get_crypto() -> Crypto:
    """The hub's Crypto, built once from settings."""
    global _crypto
    if _crypto is None:
        from django.conf import settings

        _crypto = Crypto(
            pepper=settings.OTP_PEPPER,
            encryption_key_b64=settings.ENCRYPTION_KEY,
            lookup_key=settings.LOOKUP_KEY,
        )
    return _crypto


def reset_crypto() -> None:
    """Forget the cached Crypto (tests that change secrets)."""
    global _crypto
    _crypto = None


# --- Device keys: signatures and sealing ---------------------------------------------------

class DeviceKeyError(ValueError):
    pass


def load_device_public_key(public_key_b64: str) -> ec.EllipticCurvePublicKey:
    """Accept an uncompressed/compressed SEC1 point (65/33 bytes) or a DER SPKI key."""
    try:
        raw = b64decode(public_key_b64)
    except Exception as exc:  # noqa: BLE001
        raise DeviceKeyError("public key is not valid base64") from exc
    try:
        if len(raw) in (33, 65) and raw[0] in (2, 3, 4):
            return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        key = serialization.load_der_public_key(raw)
    except Exception as exc:  # noqa: BLE001
        raise DeviceKeyError("public key is not a valid P-256 key") from exc
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise DeviceKeyError("public key must be ECDSA P-256")
    return key


def normalize_public_key(public_key_b64: str) -> str:
    key = load_device_public_key(public_key_b64)
    raw = key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64encode(raw)


def signing_string(method: str, path: str, timestamp: str, nonce: str, device_id: str | None, body: bytes) -> bytes:
    return "\n".join(
        [SIGNATURE_PREAMBLE, method.upper(), path, timestamp, nonce, device_id or "-", sha256_hex(body)]
    ).encode()


def verify_device_signature(public_key_b64: str, message: bytes, signature_b64: str) -> bool:
    """Verify an ECDSA P-256/SHA-256 signature in DER or raw r||s (64 bytes) form."""
    try:
        key = load_device_public_key(public_key_b64)
        sig = b64decode(signature_b64)
    except Exception:  # noqa: BLE001
        return False
    if len(sig) == 64:
        sig = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
    try:
        key.verify(sig, message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False


def seal_for_device(public_key_b64: str, plaintext: str, *, aad: str) -> dict[str, str]:
    """Encrypt `plaintext` so only the holder of the device's private key can read it."""
    recipient = load_device_public_key(public_key_b64)
    ephemeral = ec.generate_private_key(ec.SECP256R1())
    shared = ephemeral.exchange(ec.ECDH(), recipient)
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=DEVICE_SEAL_INFO).derive(shared)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode(), aad.encode())
    epk = ephemeral.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return {"alg": DEVICE_SEAL_ALG, "epk": b64encode(epk), "nonce": b64encode(nonce), "ct": b64encode(ct), "aad": aad}


def open_device_seal(private_key: ec.EllipticCurvePrivateKey, sealed: dict[str, str]) -> str:
    """The device side of `seal_for_device` (used by tests and reference clients)."""
    epk = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64decode(sealed["epk"]))
    shared = private_key.exchange(ec.ECDH(), epk)
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=DEVICE_SEAL_INFO).derive(shared)
    return AESGCM(key).decrypt(b64decode(sealed["nonce"]), b64decode(sealed["ct"]), sealed["aad"].encode()).decode()
