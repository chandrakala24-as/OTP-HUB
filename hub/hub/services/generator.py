"""OTP Generator: 6 digits from a secure random generator; only an HMAC hash is stored."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ..crypto import Crypto, generate_code


@dataclass(frozen=True)
class NewCode:
    request_id: str
    code: str  # handed to the delivery plan only; never logged or stored in clear
    hash: str


def new_code(crypto: Crypto) -> NewCode:
    request_id = str(uuid.uuid4())
    code = generate_code()
    return NewCode(request_id=request_id, code=code, hash=crypto.hash_code(request_id, code))
