"""App inbox: the "app" channel, for company apps that show codes in their own OTP section.

The hub keeps each code, encrypted, under the app + user it belongs to until it is used,
replaced, locked out or expired. The company app's *server* reads it with its API key
(GET /v1/otp/inbox) and shows it only to that signed-in user, e.g. in a parent portal.

Anyone holding the API key can read these codes, so a code sent this way proves only that
the person was signed in to the company app as that user. Call the inbox from your server,
never from a browser, and only for the user who is signed in.
"""

from __future__ import annotations

import json
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from redis.client import Pipeline

from ..crypto import Crypto, get_crypto
from ..models import ClientApp
from ..redisconn import get_redis
from ..rules import PURPOSE_LABELS
from . import tracker
from .expiry import OtpKeys, inbox_index_key, inbox_key
from .router import DeliveryPlan

INDEX_TTL_SECONDS = 3600


def _seen_key(request_id: str) -> str:
    return f"inboxs:{request_id}"


def stage_inbox_entry(pipe: Pipeline, crypto: Crypto, keys: OtpKeys, plan: DeliveryPlan, ttl: int) -> None:
    """Queue the writes that put a new code in the user's inbox (part of the send transaction)."""
    entry = {
        "request_id": plan.request_id,
        "code": plan.code,
        "purpose": plan.purpose,
        "message": plan.message,
        "app_name": plan.app_name,
        "created_at": plan.created_at,
        "expires_at": plan.expires_at,
    }
    token = crypto.encrypt(json.dumps(entry), context=f"inbox:{plan.request_id}")
    index = inbox_index_key(keys.app_id, keys.user_key)
    pipe.set(inbox_key(keys.app_id, keys.user_key, plan.request_id), token, ex=ttl)
    pipe.sadd(index, plan.request_id)
    pipe.expire(index, INDEX_TTL_SECONDS)


def inbox_codes(app: ClientApp, user_ref: str, purpose: str | None = None) -> list[dict[str, Any]]:
    """Live codes waiting for this user of this app, newest first."""
    r = get_redis()
    crypto = get_crypto()
    app_id = str(app.id)
    user_key = crypto.user_key(app_id, user_ref)
    index = inbox_index_key(app_id, user_key)
    request_ids = sorted(r.smembers(index))
    if not request_ids:
        return []
    values = r.mget([inbox_key(app_id, user_key, rid) for rid in request_ids])

    now = int(time.time())
    items: list[dict[str, Any]] = []
    gone: list[str] = []
    for rid, token in zip(request_ids, values):
        if token is None:
            gone.append(rid)
            continue
        try:
            entry = json.loads(crypto.decrypt(token, context=f"inbox:{rid}"))
        except (ValueError, InvalidTag):
            gone.append(rid)
            continue
        if entry.get("request_id") != rid or entry["expires_at"] <= now:
            continue
        if purpose is not None and entry["purpose"] != purpose:
            continue
        entry["purpose_label"] = PURPOSE_LABELS.get(entry["purpose"], entry["purpose"])
        entry["expires_in"] = entry["expires_at"] - now
        items.append(entry)
    if gone:
        r.srem(index, *gone)

    # The first time the app fetches a code, the user can see it: that's "delivered".
    for entry in items:
        if r.set(_seen_key(entry["request_id"]), 1, ex=max(entry["expires_in"], 1), nx=True):
            tracker.mark_delivered(entry["request_id"], "app", detail={"via": "inbox"})

    return sorted(items, key=lambda e: (e["created_at"], e["expires_at"]), reverse=True)
