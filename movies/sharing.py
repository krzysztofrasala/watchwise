"""Shared lists: a watchlist snapshot carried entirely inside the link.

There are no accounts and the Render disk is ephemeral, so nothing is stored on the server. The link holds the
TMDB ids (base36, dot separated) plus an optional display name in the query string. Anyone with the link sees the
list and can copy it into their own watchlist; later changes of the original list are not propagated.
"""

from __future__ import annotations

import re

MAX_SHARED_TITLES = 100
MAX_NAME_LENGTH = 40
MAX_TOKEN_LENGTH = 700
MAX_MOVIE_ID = 10**9  # sanity bound; TMDB ids are far below this

TOKEN_RE = re.compile(r"^[0-9a-z]+(?:\.[0-9a-z]+)*$")
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def _to_base36(number: int) -> str:
    if number == 0:
        return "0"
    out = []
    while number:
        number, rest = divmod(number, 36)
        out.append(_DIGITS[rest])
    return "".join(reversed(out))


def encode_ids(movie_ids: list[int]) -> tuple[str, int]:
    """Return (token, number of ids dropped because of MAX_SHARED_TITLES). Order is kept, duplicates removed."""
    unique = []
    for raw in movie_ids:
        try:
            mid = int(raw)
        except (TypeError, ValueError):
            continue
        if 0 < mid < MAX_MOVIE_ID and mid not in unique:
            unique.append(mid)
    kept = unique[:MAX_SHARED_TITLES]
    return ".".join(_to_base36(mid) for mid in kept), len(unique) - len(kept)


def decode_token(token: str) -> list[int] | None:
    """Ids carried by a token, or None when the token is malformed. Never raises."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN_LENGTH or not TOKEN_RE.match(token):
        return None
    ids: list[int] = []
    for part in token.split("."):
        if len(part) > 7:  # 36**7 > MAX_MOVIE_ID, so longer parts cannot be valid ids
            return None
        mid = int(part, 36)
        if not 0 < mid < MAX_MOVIE_ID:
            return None
        if mid not in ids:
            ids.append(mid)
    if len(ids) > MAX_SHARED_TITLES:
        return None
    return ids


def clean_name(raw: str | None) -> str:
    """Display name from the query string: printable characters only, trimmed, length-capped."""
    text = "".join(ch for ch in (raw or "") if ch.isprintable())
    return re.sub(r"\s+", " ", text).strip()[:MAX_NAME_LENGTH]
