"""Single-title details (trailer, cast, VOD), localized basics/fallback titles and similar titles."""
from __future__ import annotations

from django.core.cache import cache

from .. import i18n
from .client import BASE_URL, DETAILS_CACHE_TTL, _tmdb_get, _tmdb_get_cached, get_api_key
from .images import get_backdrop_url, get_poster_url, get_profile_url
from .providers import _format_provider, get_direct_provider_links, get_justwatch_url, get_offline_vod

def _fetch_movie_details_uncached(movie_id: int, lang: str = "PL", media_type: str = None) -> dict | None:
    api_key = get_api_key()
    if not api_key:
        return get_offline_vod(movie_id, lang=lang)
    lang_code = lang.upper() if lang else "PL"
    tmdb_lang = i18n.lang_cfg(lang_code, "tmdb")
    region_code = i18n.lang_cfg(lang_code, "region")

    try:
        params = {
            "api_key": api_key,
            "append_to_response": "videos,credits,watch/providers",
            "language": tmdb_lang
        }

        data = None
        is_tv = False

        if media_type == "tv":
            data = _tmdb_get(f"{BASE_URL}/tv/{movie_id}", params, timeout=4)
            is_tv = True
        elif media_type == "movie":
            data = _tmdb_get(f"{BASE_URL}/movie/{movie_id}", params, timeout=4)
            is_tv = False
        else:
            # Auto-detect when media_type is not explicitly specified
            # First check if movie_id is in local movies dataset (which only has movies)
            is_local = False
            try:
                from . import services
                is_local = services.get_movie_by_id(movie_id) is not None
            except Exception:
                pass

            if is_local:
                data = _tmdb_get(f"{BASE_URL}/movie/{movie_id}", params, timeout=4)
                is_tv = False
            else:
                # Check movie first
                m_data = _tmdb_get(f"{BASE_URL}/movie/{movie_id}", params, timeout=4)
                m_status = m_data.get("status_code") if m_data else 34
                m_votes = m_data.get("vote_count", 0) if (m_data and not m_status) else 0
                m_has_poster = bool(m_data.get("poster_path")) if (m_data and not m_status) else False

                # If movie 404 or obscure title with no poster / < 15 votes, inspect TV endpoint
                if not m_data or m_status == 34 or (m_votes < 15 and not m_has_poster):
                    tv_data = _tmdb_get(f"{BASE_URL}/tv/{movie_id}", params, timeout=4)
                    if tv_data and not tv_data.get("status_code"):
                        tv_votes = tv_data.get("vote_count", 0)
                        if tv_votes >= m_votes:
                            data = tv_data
                            is_tv = True

                if not data:
                    data = m_data
                    is_tv = False

        if data and not data.get("status_code"):
            trailer_key = None
            videos = data.get("videos", {}).get("results", [])
            
            # Find trailer or teaser in localized videos
            for v in videos:
                if v.get("site") == "YouTube" and v.get("type") in ["Trailer", "Teaser"]:
                    trailer_key = v.get("key")
                    break
            
            # If no localized trailer, fallback to English videos
            if not trailer_key and tmdb_lang != "en-US":
                try:
                    endpoint = "tv" if is_tv else "movie"
                    v_res = _tmdb_get(f"{BASE_URL}/{endpoint}/{movie_id}/videos", {"api_key": api_key, "language": "en-US"}, timeout=3)
                    if v_res and "results" in v_res:
                        en_videos = v_res.get("results", [])
                        for v in en_videos:
                            if v.get("site") == "YouTube" and v.get("type") in ["Trailer", "Teaser"]:
                                trailer_key = v.get("key")
                                break
                except Exception:
                    pass

            cast_raw = data.get("credits", {}).get("cast", [])[:8]
            cast_list = []
            for c in cast_raw:
                cast_list.append({
                    "name": c.get("name"),
                    "character": c.get("character"),
                    "profile_url": get_profile_url(c.get("profile_path"))
                })

            if is_tv:
                director = next((c.get("name") for c in data.get("created_by", []) if c.get("name")), None)
                if not director:
                    director = next((c.get("name") for c in data.get("credits", {}).get("crew", []) if c.get("job") in ["Executive Producer", "Director"]), None)
            else:
                director = next((c.get("name") for c in data.get("credits", {}).get("crew", []) if c.get("job") == "Director"), None)

            # Extract VOD providers for region (fallback to PL/US)
            watch_results = data.get("watch/providers", {}).get("results", {})
            reg_providers = watch_results.get(region_code, {}) or watch_results.get("US" if region_code == "US" else "PL", {}) or watch_results.get("PL", {})
            
            movie_title = data.get("title") or data.get("name") or data.get("original_title") or data.get("original_name") or ""
            justwatch_url = reg_providers.get("link")
            if not justwatch_url and movie_title:
                justwatch_url = get_justwatch_url(movie_title, lang=lang)

            # Extract 100% genuine direct provider links from TMDB/JustWatch page
            direct_links_map = get_direct_provider_links(justwatch_url) if justwatch_url else {}

            flatrate = reg_providers.get("flatrate", [])
            rent = reg_providers.get("rent", [])
            buy = reg_providers.get("buy", [])
            
            vod_flatrate = [_format_provider(p, movie_title, justwatch_url, region_code, "flatrate", direct_links_map) for p in flatrate]
            vod_rent = [_format_provider(p, movie_title, justwatch_url, region_code, "rent", direct_links_map) for p in rent]
            vod_buy = [_format_provider(p, movie_title, justwatch_url, region_code, "buy", direct_links_map) for p in buy]

            vod_list = []
            seen_ids = set()
            for p in (vod_flatrate + vod_rent + vod_buy):
                if p["id"] not in seen_ids:
                    seen_ids.add(p["id"])
                    vod_list.append(p)

            # Offline fallback if providers are empty
            if not vod_list:
                offline = get_offline_vod(movie_id, title=movie_title, lang=lang)
                if offline:
                    vod_flatrate = offline.get("vod_flatrate", [])
                    vod_rent = offline.get("vod_rent", [])
                    vod_buy = offline.get("vod_buy", [])
                    vod_list = offline.get("vod_providers", [])

            res_dict = {
                "title": movie_title,
                "tagline": data.get("tagline", ""),
                "overview": data.get("overview", "") or data.get("tagline", ""),
                "trailer_key": trailer_key,
                "justwatch_url": justwatch_url,
                "cast": [c["name"] for c in cast_list[:5]],
                "cast_details": cast_list,
                "director": director,
                "poster_path": data.get("poster_path"),
                "poster_url": get_poster_url(data.get("poster_path")),
                "backdrop_path": data.get("backdrop_path"),
                "backdrop_url": get_backdrop_url(data.get("backdrop_path")),
                "vote_count": data.get("vote_count", 0),
                "vote_average": round(float(data.get("vote_average", 0.0)), 1),
                "vod_flatrate": vod_flatrate,
                "vod_rent": vod_rent,
                "vod_buy": vod_buy,
                "vod_providers": vod_list,
                "is_tv": is_tv,
                "media_type": "tv" if is_tv else "movie",
            }

            if is_tv:
                seasons = data.get("number_of_seasons", 0)
                episodes = data.get("number_of_episodes", 0)
                first_air = data.get("first_air_date") or ""
                res_dict["year"] = int(first_air[:4]) if first_air[:4].isdigit() else 0
                res_dict["seasons"] = seasons
                res_dict["episodes"] = episodes
                if lang_code == "PL":
                    res_dict["tv_info"] = f"{seasons} sez. • {episodes} odc."
                else:
                    res_dict["tv_info"] = f"{seasons} seasons • {episodes} eps."

            return res_dict
    except Exception:
        pass
    return get_offline_vod(movie_id, lang=lang)


def fetch_movie_details(movie_id: int, lang: str = "PL", media_type: str = None) -> dict | None:
    """Full details (trailer, cast, exact VOD deep links). Heavy: use for a single title, not for lists."""
    key = f"details_{(lang or 'PL').upper()}_{media_type or 'auto'}_{movie_id}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    details = _fetch_movie_details_uncached(movie_id, lang=lang, media_type=media_type)
    if details and details.get("title"):  # only cache full TMDB details, not transient offline fallbacks
        cache.set(key, details, DETAILS_CACHE_TTL)
    return details


LOCALIZED_BASICS_TTL = 60 * 60 * 24


def _needs_title_fallback(raw: dict, lang: str | None) -> bool:
    """TMDB has no translation when the "localized" title is just the original one (e.g. Chinese or Spanish
    in a Ukrainian UI). English is then a more readable fallback than the original script."""
    code = (lang or "PL").lower()[:2]
    title = raw.get("title") or raw.get("name") or ""
    original = raw.get("original_title") or raw.get("original_name") or ""
    orig_lang = (raw.get("original_language") or "").lower()
    return bool(title) and title == original and orig_lang not in ("", "en", code) and code != "en"


def apply_title_fallback(items: list[dict], lang: str | None) -> list[dict]:
    """Replace untranslated titles (and empty overviews) with the English ones, fetched in parallel + cached."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [it for it in items if it.get("_fb")]
    def _fix(it):
        en = fetch_localized_basics(it.get("movie_id"), "EN", it.get("media_type"))
        if en.get("title"):
            it["title"] = en["title"]
        if not it.get("overview") and en.get("overview"):
            it["overview"] = en["overview"]
        it.pop("_fb", None)
    if todo:
        with ThreadPoolExecutor(max_workers=min(len(todo), 8)) as ex:
            list(ex.map(_fix, todo))
    return items


def fetch_localized_basics(movie_id, lang: str = "PL", media_type: str | None = None) -> dict:
    """Title, overview, tagline and poster of a title in the UI language (one cached TMDB request).

    The bundled dataset only has one language, so for every other UI language catalog cards are localized
    from here. Returns {} on any failure so callers can keep the dataset values.
    """
    api_key = get_api_key()
    if not api_key or not movie_id:
        return {}
    endpoint = "tv" if media_type == "tv" else "movie"
    data = _tmdb_get_cached(f"{BASE_URL}/{endpoint}/{int(movie_id)}",
                            {"api_key": api_key, "language": i18n.lang_cfg(lang, "tmdb")},
                            ttl=LOCALIZED_BASICS_TTL, timeout=4)
    if not data or data.get("status_code"):
        return {}
    basics = {
        "title": data.get("title") or data.get("name") or "",
        "overview": data.get("overview") or "",
        "tagline": data.get("tagline") or "",
        "poster_path": data.get("poster_path") or "",
        "backdrop_path": data.get("backdrop_path") or "",
    }
    if _needs_title_fallback(data, lang) or not basics["overview"]:
        en = fetch_localized_basics(movie_id, "EN", media_type) if (lang or "PL").upper() != "EN" else {}
        if _needs_title_fallback(data, lang) and en.get("title"):
            basics["title"] = en["title"]
        if not basics["overview"]:
            basics["_overview_fallback"] = en.get("overview") or ""
    return basics


def fetch_similar_movies(movie_id: int, lang: str = "PL", limit: int = 6) -> list[dict]:
    """TMDB recommendations for a movie (fallback when it is not in the local dataset)."""
    api_key = get_api_key()
    if not api_key:
        return []
    data = _tmdb_get(f"{BASE_URL}/movie/{int(movie_id)}/recommendations",
                     {"api_key": api_key, "language": i18n.lang_cfg(lang, "tmdb")})
    items = []
    for e in (data or {}).get("results", []):
        if not e.get("poster_path") or e.get("adult"):
            continue
        d = e.get("release_date") or ""
        items.append({
            "movie_id": e["id"],
            "title": e.get("title") or e.get("original_title") or "",
            "media_type": "movie",
            "is_tv": False,
            "year": int(d[:4]) if d[:4].isdigit() else None,
            "poster_url": get_poster_url(e.get("poster_path")),
            "backdrop_url": get_backdrop_url(e.get("backdrop_path")),
            "vote_average": round(float(e.get("vote_average") or 0.0), 1),
            "overview": e.get("overview", ""),
            "_fb": _needs_title_fallback(e, lang),
        })
        if len(items) >= limit:
            break
    return apply_title_fallback(items, lang)
