"""Moving a profile between your own devices (computer -> phone) with a short one-time code.

No accounts and an ephemeral disk, so the profile snapshot lives in the server cache for a few minutes under a
random code. The code is shown as text and as a QR code; opening it only previews the snapshot, and it is consumed
by an explicit confirmation on the receiving device, so link previews and crawlers cannot use it up.
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from django.core.cache import cache

from . import profiles

CODE_LENGTH = 8
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0, 1: easy to read out and to type
TTL_SECONDS = 10 * 60
_CODE_RE = re.compile(rf"^[{CODE_ALPHABET}]{{{CODE_LENGTH}}}$")


def normalize_code(raw: str | None) -> str | None:
    """Accept 'abcd-efgh', 'ABCD EFGH' ...; return the canonical code or None."""
    code = re.sub(r"[\s\-]", "", raw or "").upper()
    return code if _CODE_RE.match(code) else None


def format_code(code: str) -> str:
    return f"{code[:CODE_LENGTH // 2]}-{code[CODE_LENGTH // 2:]}"


def _key(code: str) -> str:
    return f"transfer:{code}"


def snapshot(session) -> dict[str, Any]:
    """JSON-safe copy of the active profile."""
    profile = profiles.get_profile_data(session).get(profiles.get_active_profile_name(session), {})
    return {
        "name": profiles.get_active_profile_name(session),
        "watchlist": list(profile.get("watchlist", [])),
        "watched": list(profile.get("watched", [])),
        "ratings": {str(mid): stars for mid, stars in profile.get("ratings", {}).items()},
        "vod_subscriptions": list(profile.get("vod_subscriptions", [])),
    }


def is_empty(data: dict[str, Any]) -> bool:
    return not (data["watchlist"] or data["watched"] or data["ratings"])


def store(data: dict[str, Any]) -> str:
    """Save a snapshot under a fresh unguessable code."""
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        if cache.add(_key(code), data, TTL_SECONDS):
            return code


def peek(code: str) -> dict[str, Any] | None:
    return cache.get(_key(code))


def consume(code: str) -> dict[str, Any] | None:
    """Return the snapshot and burn the code; only one of several concurrent callers can succeed."""
    data = cache.get(_key(code))
    if data is None or not cache.delete(_key(code)):
        return None
    return data
