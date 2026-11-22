"""Watchlist VOD alerts: notice when a watchlist title lands on one of the user's streaming services.

There is no background worker (the Render free tier sleeps between visits), so availability is compared on
demand. Each profile keeps a snapshot of the flatrate providers already known for every watchlist title in the
current watch-provider region. A subscribed service that is missing from the snapshot is an alert until the
user marks it as seen.
"""

from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import i18n, profiles, services, tmdb

BADGE_RECHECK_SECONDS = 15 * 60  # the nav badge reuses its last result for this long unless the inputs change
_BADGE_KEY = "vod_alerts_badge"
_SNAPSHOT_KEY = "vod_seen"


def diff_availability(
    seen: dict[str, list[int]],
    current: dict[int, set[int]],
    subscriptions: set[int],
    watchlist_ids: list[int],
) -> tuple[dict[int, list[int]], dict[str, list[int]]]:
    """Compare current flatrate providers with the snapshot; return (alerts, updated snapshot).

    seen     -- snapshot {str(movie_id): [provider ids]} (string keys: the session is stored as JSON)
    current  -- {movie_id: provider ids} only for titles with a fresh TMDB answer
    alerts   -- {movie_id: [newly available subscribed provider ids]}

    Rules:
    - a title seen for the first time is only recorded: it was already streaming when it was added;
    - providers outside the user's subscriptions are absorbed silently, so subscribing to a service later
      does not flood the user with titles that were there all along;
    - the snapshot never shrinks while the title stays on the watchlist, so a flaky TMDB answer cannot
      re-trigger an alert the user has already seen. Titles that left the watchlist are dropped.
    """
    on_watchlist = {str(mid) for mid in watchlist_ids}
    updated = {key: list(ids) for key, ids in seen.items() if key in on_watchlist}
    alerts: dict[int, list[int]] = {}
    for mid, providers in current.items():
        key = str(mid)
        if key not in on_watchlist:
            continue
        if key not in updated:
            updated[key] = sorted(providers)
            continue
        known = set(updated[key]) | (providers - subscriptions)
        updated[key] = sorted(known)
        new = sorted((providers & subscriptions) - known)
        if new:
            alerts[mid] = new
    return alerts, updated


def _active_profile(session) -> dict[str, Any] | None:
    return profiles.get_profile_data(session).get(profiles.get_active_profile_name(session))


def _load_snapshot(session, region: str) -> dict[str, list[int]]:
    profile = _active_profile(session) or {}
    data = profile.get(_SNAPSHOT_KEY)
    if not isinstance(data, dict) or data.get("region") != region or not isinstance(data.get("titles"), dict):
        return {}  # nothing stored yet, or the UI language now maps to another provider region
    return data["titles"]


def _save_snapshot(session, region: str, titles: dict[str, list[int]]) -> None:
    profile = _active_profile(session)
    if profile is None:
        return
    value = {"region": region, "titles": titles}
    if profile.get(_SNAPSHOT_KEY) != value:
        profile[_SNAPSHOT_KEY] = value
        session.modified = True


def _lookup(movie_id: int, lang: str) -> dict | None:
    """Card data plus live flatrate providers for one watchlist title; None when TMDB gave no fresh answer."""
    movie = services.get_movie_by_id(movie_id, lang=lang)
    media_type = None
    if movie:
        movie = dict(movie)
    else:
        details = tmdb.fetch_movie_details(movie_id, lang=lang)
        if not details or not details.get("title"):
            return None
        movie = {key: details.get(key) for key in ("title", "year", "poster_path", "poster_url", "is_tv", "tv_info")}
        movie["movie_id"] = movie_id
        media_type = "tv" if details.get("is_tv") else None
    vod = tmdb.fetch_vod_info(movie_id, lang=lang, media_type=media_type, title=movie.get("title") or "")
    if not vod.get("live", True):
        return None
    movie["vod_flatrate"] = vod.get("vod_flatrate", [])
    return movie


def _lookup_all(movie_ids: list[int], lang: str) -> dict[int, dict]:
    if not movie_ids:
        return {}
    with ThreadPoolExecutor(max_workers=min(len(movie_ids), 8)) as executor:
        found = executor.map(lambda mid: _lookup(mid, lang), movie_ids)
        return {mid: movie for mid, movie in zip(movie_ids, found) if movie}


def _provider_ids(movie: dict) -> set[int]:
    return {p["id"] for p in movie.get("vod_flatrate", []) if p.get("id") is not None}


def _inputs(session, lang: str) -> tuple[str, list[int], set[int]]:
    return (
        i18n.lang_cfg(lang, "region"),
        list(profiles.get_active_watchlist(session)),
        set(profiles.get_active_vod_subscriptions(session)),
    )


def _fingerprint(session, region: str, watchlist_ids: list[int], subscriptions: set[int]) -> str:
    raw = "|".join([
        profiles.get_active_profile_name(session),
        region,
        ",".join(map(str, sorted(subscriptions))),
        ",".join(map(str, sorted(watchlist_ids))),
    ])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _remember_badge(session, region: str, watchlist_ids: list[int], subscriptions: set[int], count: int) -> None:
    session[_BADGE_KEY] = {
        "key": _fingerprint(session, region, watchlist_ids, subscriptions),
        "count": count,
        "at": time.time(),
    }


def check(session, lang: str) -> list[dict]:
    """Refresh the active profile's snapshot and return its pending alerts in watchlist order.

    Each alert is the title's card data with `new_providers`: the subscribed services it just arrived on.
    """
    region, watchlist_ids, subscriptions = _inputs(session, lang)
    movies = _lookup_all(watchlist_ids, lang)
    current = {mid: _provider_ids(movie) for mid, movie in movies.items()}
    alerts, snapshot = diff_availability(_load_snapshot(session, region), current, subscriptions, watchlist_ids)
    _save_snapshot(session, region, snapshot)

    result = []
    for mid in watchlist_ids:
        if mid in alerts:
            movie = movies[mid]
            new_ids, seen_ids = set(alerts[mid]), set()
            movie["new_providers"] = []
            for p in movie["vod_flatrate"]:
                if p.get("id") in new_ids and p["id"] not in seen_ids:
                    seen_ids.add(p["id"])
                    movie["new_providers"].append(p)
            result.append(movie)
    _remember_badge(session, region, watchlist_ids, subscriptions, len(result))
    return result


def dismiss(session, lang: str) -> None:
    """Mark everything currently streaming for the watchlist as seen."""
    region, watchlist_ids, subscriptions = _inputs(session, lang)
    current = {mid: _provider_ids(movie) for mid, movie in _lookup_all(watchlist_ids, lang).items()}
    _, snapshot = diff_availability(_load_snapshot(session, region), current, subscriptions, watchlist_ids)
    for mid, providers in current.items():
        snapshot[str(mid)] = sorted(set(snapshot.get(str(mid), [])) | providers)
    _save_snapshot(session, region, snapshot)
    _remember_badge(session, region, watchlist_ids, subscriptions, 0)


def badge_count(session, lang: str) -> int:
    """Number of titles with pending alerts, rechecked at most every BADGE_RECHECK_SECONDS per session."""
    region, watchlist_ids, subscriptions = _inputs(session, lang)
    if not watchlist_ids:
        return 0
    state = session.get(_BADGE_KEY)
    if (
        isinstance(state, dict)
        and state.get("key") == _fingerprint(session, region, watchlist_ids, subscriptions)
        and time.time() - float(state.get("at", 0)) < BADGE_RECHECK_SECONDS
    ):
        return int(state.get("count", 0))
    return len(check(session, lang))
