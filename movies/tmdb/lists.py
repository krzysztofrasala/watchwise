"""Lists from TMDB: multi search, person credits, trending and upcoming."""
from __future__ import annotations

from .. import i18n
from .client import BASE_URL, LIST_CACHE_TTL, _tmdb_get, _tmdb_get_cached, _ttl_cached, get_api_key
from .details import _needs_title_fallback, apply_title_fallback
from .images import get_backdrop_url, get_poster_url

@_ttl_cached(LIST_CACHE_TTL)
def search_tmdb_multi(query: str, lang: str = "PL", limit: int = 8) -> list[dict]:
    """Search movies and TV series via TMDB multi search API."""
    if not query or len(query.strip()) < 2:
        return []
    api_key = get_api_key()
    if not api_key:
        return []
    tmdb_lang = i18n.lang_cfg(lang, "tmdb")

    try:
        url = f"{BASE_URL}/search/multi"
        params = {
            "api_key": api_key,
            "query": query.strip(),
            "language": tmdb_lang,
            "include_adult": False
        }
        res_data = _tmdb_get(url, params, timeout=4)
        if res_data and "results" in res_data:
            results = res_data.get("results", [])
            items = []
            seen_ids = set()

            def _append_media_item(entry: dict) -> None:
                m_type = entry.get("media_type")
                if m_type not in ["movie", "tv"]:
                    return
                movie_id = entry.get("id")
                title = entry.get("title") or entry.get("name") or entry.get("original_title") or entry.get("original_name")
                if not title or not movie_id or movie_id in seen_ids:
                    return
                seen_ids.add(movie_id)
                date_str = entry.get("release_date") or entry.get("first_air_date") or ""
                year = int(date_str[:4]) if date_str[:4].isdigit() else None
                items.append({
                    "movie_id": movie_id,
                    "title": title,
                    "media_type": m_type,
                    "is_tv": (m_type == "tv"),
                    "media_badge": f"📺 {i18n.t('badge_tv', lang)}" if m_type == "tv" else f"🎬 {i18n.t('badge_movie', lang)}",
                    "year": year,
                    "poster_url": get_poster_url(entry.get("poster_path")),
                    "backdrop_url": get_backdrop_url(entry.get("backdrop_path")),
                    "vote_average": round(float(entry.get("vote_average", 0.0)), 1),
                    "overview": entry.get("overview", ""),
                    "_fb": _needs_title_fallback(entry, lang),
                })

            for item in results:
                m_type = item.get("media_type")
                if m_type in ["movie", "tv"]:
                    _append_media_item(item)
                elif m_type == "person":
                    for kf in item.get("known_for", []):
                        _append_media_item(kf)
                        if len(items) >= limit:
                            break
                if len(items) >= limit:
                    break
            return apply_title_fallback(items, lang)
    except Exception:
        pass
    return []


TMDB_GENRE_IDS = {
    "Action": 28, "Adventure": 12, "Animation": 16, "Comedy": 35, "Crime": 80, "Documentary": 99,
    "Drama": 18, "Family": 10751, "Fantasy": 14, "History": 36, "Horror": 27, "Music": 10402,
    "Mystery": 9648, "Romance": 10749, "Science Fiction": 878, "TV Movie": 10770, "Thriller": 53,
    "War": 10752, "Western": 37,
}


def search_person_movies(
    name: str,
    lang: str = "PL",
    limit: int = 6,
    genre: str | None = None,
    year_min: int | None = None,
    year_max: int | None = None,
    vote_min: float | None = None,
    language: str | None = None,
    sort_by: str = "popularity",
) -> tuple[str | None, list[dict]]:
    """Find a person (actor/director) by name and return (canonical_name, their most popular movies)."""
    if not name or len(name.strip()) < 3:
        return None, []
    api_key = get_api_key()
    if not api_key:
        return None, []
    tmdb_lang = i18n.lang_cfg(lang, "tmdb")
    try:
        found = _tmdb_get_cached(f"{BASE_URL}/search/person",
                          {"api_key": api_key, "query": name.strip(), "language": tmdb_lang, "include_adult": False})
        people = (found or {}).get("results") or []
        if not people:
            return None, []
        person = max(people[:3], key=lambda p: p.get("popularity") or 0)
        if (person.get("popularity") or 0) < 3:
            return None, []
        credits = _tmdb_get_cached(f"{BASE_URL}/person/{person['id']}/movie_credits",
                            {"api_key": api_key, "language": tmdb_lang})
        entries = (credits or {}).get("cast", []) + (credits or {}).get("crew", [])
        entries = [e for e in entries if e.get("poster_path") and (e.get("vote_count") or 0) >= 50 and not e.get("adult")]

        def _year(e: dict) -> int:
            d = e.get("release_date") or ""
            return int(d[:4]) if d[:4].isdigit() else 0

        gid = TMDB_GENRE_IDS.get(genre or "")
        if gid:
            entries = [e for e in entries if gid in (e.get("genre_ids") or [])]
        if year_min:
            entries = [e for e in entries if _year(e) >= int(year_min)]
        if year_max:
            entries = [e for e in entries if 0 < _year(e) <= int(year_max)]
        if vote_min:
            entries = [e for e in entries if (e.get("vote_average") or 0) >= float(vote_min)]
        if language:
            entries = [e for e in entries if (e.get("original_language") or "").lower() == language.lower()]

        if sort_by == "year_desc":
            entries.sort(key=_year, reverse=True)
        elif sort_by == "year_asc":
            entries.sort(key=_year)
        elif sort_by == "vote_asc":
            entries.sort(key=lambda e: e.get("vote_average") or 0)
        else:
            entries.sort(key=lambda e: e.get("popularity") or 0, reverse=True)
        items, seen = [], set()
        for e in entries:
            mid = e.get("id")
            if not mid or mid in seen:
                continue
            seen.add(mid)
            date_str = e.get("release_date") or ""
            items.append({
                "movie_id": mid,
                "title": e.get("title") or e.get("original_title") or "",
                "media_type": "movie",
                "is_tv": False,
                "year": int(date_str[:4]) if date_str[:4].isdigit() else None,
                "poster_url": get_poster_url(e.get("poster_path")),
                "backdrop_url": get_backdrop_url(e.get("backdrop_path")),
                "vote_average": round(float(e.get("vote_average") or 0.0), 1),
                "overview": e.get("overview", ""),
                "_fb": _needs_title_fallback(e, lang),
            })
            if len(items) >= limit:
                break
        return person.get("name"), apply_title_fallback(items, lang)
    except Exception:
        return None, []


@_ttl_cached(LIST_CACHE_TTL)
def fetch_trending(media_type: str = "movie", time_window: str = "day", lang: str = "PL", limit: int = 12) -> list[dict]:
    """Fetch trending movies or TV series from TMDB API."""
    api_key = get_api_key()
    if not api_key:
        return []
    tmdb_lang = i18n.lang_cfg(lang, "tmdb")
    valid_type = "tv" if media_type == "tv" else "movie"

    try:
        url = f"{BASE_URL}/trending/{valid_type}/{time_window}"
        params = {
            "api_key": api_key,
            "language": tmdb_lang,
        }
        res_data = _tmdb_get(url, params, timeout=4)
        if res_data and "results" in res_data:
            results = res_data.get("results", [])
            items = []
            for item in results:
                movie_id = item.get("id")
                title = item.get("title") or item.get("name") or item.get("original_title") or item.get("original_name")
                if not title or not movie_id:
                    continue

                date_str = item.get("release_date") or item.get("first_air_date") or ""
                year = int(date_str[:4]) if date_str[:4].isdigit() else None

                items.append({
                    "movie_id": movie_id,
                    "title": title,
                    "media_type": valid_type,
                    "is_tv": (valid_type == "tv"),
                    "media_badge": f"📺 {i18n.t('badge_tv', lang)}" if valid_type == "tv" else f"🎬 {i18n.t('badge_movie', lang)}",
                    "year": year,
                    "poster_path": item.get("poster_path"),
                    "backdrop_path": item.get("backdrop_path"),
                    "poster_url": get_poster_url(item.get("poster_path")),
                    "backdrop_url": get_backdrop_url(item.get("backdrop_path")),
                    "vote_average": round(float(item.get("vote_average", 0.0)), 1),
                    "overview": item.get("overview", ""),
                    "_fb": _needs_title_fallback(item, lang),
                    "release_date": date_str,
                })
                if len(items) >= limit:
                    break
            return apply_title_fallback(items, lang)
    except Exception:
        pass
    return []


@_ttl_cached(LIST_CACHE_TTL)
def fetch_upcoming(lang: str = "PL", limit: int = 12) -> list[dict]:
    """Fetch upcoming movies from TMDB API."""
    api_key = get_api_key()
    if not api_key:
        return []
    tmdb_lang = i18n.lang_cfg(lang, "tmdb")

    tmdb_region = i18n.lang_cfg(lang, "region")

    try:
        url = f"{BASE_URL}/movie/upcoming"
        params = {
            "api_key": api_key,
            "language": tmdb_lang,
            "region": tmdb_region,
        }
        res_data = _tmdb_get(url, params, timeout=4)
        if res_data and "results" in res_data:
            results = res_data.get("results", [])
            items = []
            for item in results:
                movie_id = item.get("id")
                title = item.get("title") or item.get("original_title")
                if not title or not movie_id:
                    continue

                date_str = item.get("release_date") or ""
                year = int(date_str[:4]) if date_str[:4].isdigit() else None

                items.append({
                    "movie_id": movie_id,
                    "title": title,
                    "media_type": "upcoming",
                    "badge_type": "upcoming",
                    "is_tv": False,
                    "media_badge": f"🍿 {i18n.t('badge_upcoming', lang)}",
                    "year": year,
                    "poster_path": item.get("poster_path"),
                    "backdrop_path": item.get("backdrop_path"),
                    "poster_url": get_poster_url(item.get("poster_path")),
                    "backdrop_url": get_backdrop_url(item.get("backdrop_path")),
                    "vote_average": round(float(item.get("vote_average", 0.0)), 1),
                    "overview": item.get("overview", ""),
                    "_fb": _needs_title_fallback(item, lang),
                    "release_date": date_str,
                })
                if len(items) >= limit:
                    break
            return apply_title_fallback(items, lang)
    except Exception:
        pass
    return []
