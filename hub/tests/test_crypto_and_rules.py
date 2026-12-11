from __future__ import annotations

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from hub.crypto import (
    Crypto,
    b64encode,
    generate_api_key,
    generate_code,
    hash_api_key,
    hash_code,
    open_device_seal,
    seal_for_device,
    verify_device_signature,
)
from hub.rules import DEFAULT_RULES, ValidityRule, tightening_violations

KEY = b64encode(b"k" * 32)


def test_codes_are_six_random_digits() -> None:
    codes = [generate_code() for _ in range(500)]
    assert all(len(c) == 6 and c.isdigit() for c in codes)
    assert len(set(codes)) > 450  # from secrets, not a constant or tiny space


def test_code_hash_is_bound_to_request_and_pepper() -> None:
    assert hash_code(b"p", "r1", "123456") != hash_code(b"p", "r2", "123456")
    assert hash_code(b"p", "r1", "123456") != hash_code(b"q", "r1", "123456")
    assert "123456" not in hash_code(b"p", "r1", "123456")


def test_api_keys_are_stored_as_hashes() -> None:
    key = generate_api_key()
    assert key.plaintext.startswith(key.prefix + "_")
    assert key.hash == hash_api_key(key.plaintext) and key.plaintext not in key.hash


def test_encryption_is_bound_to_context() -> None:
    crypto = Crypto(pepper="p", encryption_key_b64=KEY, lookup_key="l")
    token = crypto.encrypt("+919876543210", context="user:1:phone")
    assert "9876543210" not in token
    assert crypto.decrypt(token, context="user:1:phone") == "+919876543210"
    with pytest.raises(ValueError):
        crypto.decrypt(token, context="user:2:phone")


def test_device_seal_round_trip_and_tamper() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    pub = b64encode(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    sealed = seal_for_device(pub, '{"code":"123456"}', aad="req:dev")
    assert "123456" not in str(sealed)
    assert open_device_seal(key, sealed) == '{"code":"123456"}'
    other = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(Exception):
        open_device_seal(other, sealed)
    with pytest.raises(Exception):
        open_device_seal(key, {**sealed, "aad": "req:other"})


def test_device_signatures_accept_der_and_raw() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    pub = b64encode(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    der = key.sign(b"hello", ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    assert verify_device_signature(pub, b"hello", b64encode(der))
    assert verify_device_signature(pub, b"hello", b64encode(raw))
    assert not verify_device_signature(pub, b"hellO", b64encode(der))
    assert not verify_device_signature(pub, b"hello", "not-base64!")


def test_default_rules_match_the_design() -> None:
    #                    expiry(s) wrong resend(s) sends/h
    assert DEFAULT_RULES["login"] == ValidityRule(300, 5, 60, 5)
    assert DEFAULT_RULES["signup"] == ValidityRule(600, 5, 60, 5)
    assert DEFAULT_RULES["password_reset"] == ValidityRule(600, 3, 60, 3)
    assert DEFAULT_RULES["payment"] == ValidityRule(120, 3, 30, 3)


def test_rules_can_only_be_tightened() -> None:
    assert tightening_violations("login", ValidityRule(120, 3, 90, 2)) == []
    problems = tightening_violations("login", ValidityRule(900, 10, 10, 50))
    assert len(problems) == 4
    assert tightening_violations("login", ValidityRule(5, 0, 60, 0))  # unusable values rejected too
