"""Admin dashboard sign-in: company login (password) + 2FA through the hub itself.

Passwords are hashed with Argon2 (Django's Argon2PasswordHasher). After the second factor the
admin gets a Django session stored in Redis: signing out deletes it, so the cookie stops working.
"""

from __future__ import annotations

import secrets
import threading

from django.contrib.auth.hashers import check_password, make_password

from ..models import AdminUser

SESSION_KEY = "admin_id"
_dummy_hash: str | None = None
_dummy_lock = threading.Lock()


def hash_password(password: str) -> str:
    return make_password(password)


def _dummy() -> str:
    global _dummy_hash
    if _dummy_hash is None:
        with _dummy_lock:
            if _dummy_hash is None:
                _dummy_hash = make_password(secrets.token_hex(16))
    return _dummy_hash


def verify_password(password_hash: str | None, password: str) -> bool:
    """Always does the full hashing work, even for unknown users (no timing oracle)."""
    if not password_hash:
        check_password(password, _dummy())
        return False
    return check_password(password, password_hash)


def admin_user_ref(admin: AdminUser) -> str:
    return f"admin:{admin.id}"
