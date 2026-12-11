"""VOD providers: known services, deep links, offline fallback data and live availability."""
from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import re
import urllib.parse
from urllib.parse import quote

from django.core.cache import cache

from .. import i18n
from .client import BASE_URL, VOD_CACHE_TTL, _http_get_text, _tmdb_get, get_api_key
from .images import get_provider_logo_url

logger = logging.getLogger(__name__)

# Provider IDs for popular VOD platforms in Poland / Global
KNOWN_PROVIDERS = {
    8: {"name": "Netflix", "logo": "/rK1KljqmbvO9HQa1PBFLILWah72.png"},
    337: {"name": "Disney+", "logo": "/5eZ872CghnHFLB1j8grszbrx0dx.png"},
    119: {"name": "Prime Video", "logo": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"},
    1899: {"name": "HBO Max", "logo": "/skypuy7SXuugIQeYg0IglmzoKaS.png"},
    384: {"name": "HBO Max", "logo": "/skypuy7SXuugIQeYg0IglmzoKaS.png"},
    350: {"name": "Apple TV+", "logo": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"},
    1773: {"name": "SkyShowtime", "logo": "/ube1pVpP3FklRkeyQjlDkkC3tL2.png"},
}

SUPPORTED_VOD_SERVICES = [
    {"id": 8, "name": "Netflix", "logo_url": "https://image.tmdb.org/t/p/w92/rK1KljqmbvO9HQa1PBFLILWah72.png", "badge_color": "#E50914"},
    {"id": 1899, "name": "HBO Max", "logo_url": "https://image.tmdb.org/t/p/w92/skypuy7SXuugIQeYg0IglmzoKaS.png", "badge_color": "#002BE7"},
    {"id": 337, "name": "Disney+", "logo_url": "https://image.tmdb.org/t/p/w92/5eZ872CghnHFLB1j8grszbrx0dx.png", "badge_color": "#113CCF"},
    {"id": 119, "name": "Prime Video", "logo_url": "https://image.tmdb.org/t/p/w92/gMZdpavHmxFNnLpMHwVxfqeux2g.png", "badge_color": "#00A8E1"},
    {"id": 350, "name": "Apple TV+", "logo_url": "https://image.tmdb.org/t/p/w92/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png", "badge_color": "#A2AAAD"},
    {"id": 1773, "name": "SkyShowtime", "logo_url": "https://image.tmdb.org/t/p/w92/ube1pVpP3FklRkeyQjlDkkC3tL2.png", "badge_color": "#FFC700"},
    {"id": 505, "name": "Player", "logo_url": "https://image.tmdb.org/t/p/w92/8mtdz2Y3NW5NfiSZiBFhngFSy3S.png", "badge_color": "#00A0E2"},
    {"id": 2102, "name": "Canal+", "logo_url": "https://image.tmdb.org/t/p/w92/kxOtmlmiegOd6Mp766dYdp2Ois3.png", "badge_color": "#000000"},
]


def get_supported_vod_services() -> list[dict]:
    """Return canonical list of supported streaming platforms with logos and brand colors."""
    return list(SUPPORTED_VOD_SERVICES)


def get_provider_direct_url(provider_name: str, provider_id: int | None = None, title: str = "", justwatch_url: str = None) -> str:
    """Generate search URL for provider as fallback when exact direct link is not available."""
    title_q = quote(title.strip())
    name_lower = (provider_name or "").lower()

    if "netflix" in name_lower or provider_id == 8:
        return f"https://www.netflix.com/search?q={title_q}"
    elif "prime" in name_lower or "amazon" in name_lower or provider_id in [9, 10, 119]:
        return f"https://www.primevideo.com/search/ref=atv_nb_sr?phrase={title_q}"
    # Disney+, Max/HBO Max, SkyShowtime and Polsat Box Go have no URL-based search (their /search?q= 404s),
    # so they intentionally fall through to the JustWatch link below, which resolves to the real title page.
    elif "apple" in name_lower or "itunes" in name_lower or provider_id in [350, 2]:
        return f"https://tv.apple.com/search?term={title_q}"
    elif "crunchyroll" in name_lower or provider_id in [283, 1968]:
        return f"https://www.crunchyroll.com/search?q={title_q}"
    elif "paramount" in name_lower or provider_id == 531:
        return f"https://www.paramountplus.com/search/?q={title_q}"
    elif "hulu" in name_lower or provider_id == 15:
        return f"https://www.hulu.com/search?q={title_q}"
    elif "canal" in name_lower or provider_id in [2102, 642]:
        # Canal+ blocks direct search URLs with 403; fallback to justwatch_url with working deep redirect
        return justwatch_url if justwatch_url else "https://www.canalplus.com"
    elif "player" in name_lower or provider_id == 505:
        # Player.pl does not support search query params (returns 404); fallback to justwatch_url with working deep redirect
        return justwatch_url if justwatch_url else "https://player.pl"
    elif "rakuten" in name_lower or provider_id == 35:
        return f"https://www.rakuten.tv/search?q={title_q}"
    elif "youtube" in name_lower or provider_id == 192:
        return f"https://www.youtube.com/results?search_query={title_q}"
    elif "google" in name_lower or provider_id == 3:
        return f"https://play.google.com/store/search?c=movies&q={title_q}"
    elif "chili" in name_lower or provider_id in [230, 40]:
        return f"https://www.chili.com/search?q={title_q}"
    elif "pilot" in name_lower or provider_id == 2669:
        return f"https://pilot.wp.pl/szukaj/?q={title_q}"
    elif "viaplay" in name_lower:
        return f"https://viaplay.com/search?q={title_q}"
    elif "megogo" in name_lower:
        return f"https://megogo.net/pl/search?q={title_q}"
    elif "filmbox" in name_lower:
        return f"https://www.filmboxplus.com/pl/search?query={title_q}"
    elif justwatch_url:
        return justwatch_url
    else:
        return f"https://www.justwatch.com/search?q={title_q}"


def get_justwatch_url(title: str, lang: str = "PL") -> str:
    """Return JustWatch search URL for movie title."""
    lang_upper = (lang or "PL").upper()
    region = i18n.lang_cfg(lang_upper, "justwatch")
    return f"https://www.justwatch.com/{region}/search?q={quote(title or '')}"


def get_search_deeplinks(title: str) -> list[dict]:
    """Deprecated: Unverified fake providers removed to ensure 100% accurate availability."""
    return []


def get_direct_provider_links(watch_url: str) -> dict:
    """Exact provider deep links for a TMDB watch page, cached only when the lookup succeeded."""
    if not watch_url:
        return {}
    key = f"directlinks_{hashlib.md5(watch_url.encode('utf-8')).hexdigest()}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    links = _scrape_direct_provider_links(watch_url)
    if links:  # an empty result is usually a transient block/timeout: retry next time
        cache.set(key, links, VOD_CACHE_TTL)
    return links


def _scrape_direct_provider_links(watch_url: str) -> dict:
    """Fetch TMDB watch page (powered by JustWatch) and extract exact direct provider streaming links."""
    try:
        page = _http_get_text(watch_url, timeout=4)  # runs on the modal path: fail fast, links fall back to JustWatch
        if not page:
            return {}
        matches = re.findall(r'href=[\"\'](https://click\.justwatch\.com[^\'\"]+)[\"\']', page)
        links = {}
        for raw_url in matches:
            clean_url = html.unescape(raw_url)
            parsed = urllib.parse.urlparse(clean_url)
            qs = urllib.parse.parse_qs(parsed.query)
            dest_url = qs.get("r", [clean_url])[0]
            cx_str = qs.get("cx", [""])[0]
            if cx_str:
                try:
                    padding = len(cx_str) % 4
                    if padding:
                        cx_str += "=" * (4 - padding)
                    payload = json.loads(base64.b64decode(cx_str))
                    for d in payload.get("data", []):
                        data_dict = d.get("data", {})
                        pid = data_dict.get("providerId")
                        m_type = data_dict.get("monetizationType")
                        p_name = (data_dict.get("provider") or "").lower()
                        if pid:
                            if m_type:
                                links[(pid, m_type)] = dest_url
                            if pid not in links:
                                links[pid] = dest_url
                        if p_name:
                            if m_type:
                                links[(p_name, m_type)] = dest_url
                            if p_name not in links:
                                links[p_name] = dest_url
                except Exception:
                    pass
        return links
    except Exception as e:
        logger.warning("Error extracting direct provider links: %s", e)
        return {}


def _format_provider(
    p: dict,
    movie_title: str,
    justwatch_url: str = None,
    region_code: str = "PL",
    monetization_type: str = None,
    direct_links_map: dict = None,
) -> dict:
    pid = p.get("provider_id") or p.get("id")
    pname = p.get("provider_name") or p.get("name")

    direct_url = None
    if direct_links_map:
        if monetization_type and (pid, monetization_type) in direct_links_map:
            direct_url = direct_links_map[(pid, monetization_type)]
        elif pid and pid in direct_links_map:
            direct_url = direct_links_map[pid]
        elif pname:
            p_clean = pname.lower()
            if monetization_type and (p_clean, monetization_type) in direct_links_map:
                direct_url = direct_links_map[(p_clean, monetization_type)]
            elif p_clean in direct_links_map:
                direct_url = direct_links_map[p_clean]

    if not direct_url:
        direct_url = get_provider_direct_url(pname, pid, movie_title, justwatch_url)

    return {
        "id": pid,
        "name": pname,
        "logo_url": get_provider_logo_url(p.get("logo_path")),
        "direct_url": direct_url,
        "justwatch_url": justwatch_url,
    }


OFFLINE_VOD_DATA = {
    278: {  # The Shawshank Redemption
        "US": {
            "flatrate": [{"id": 1899, "name": "HBO Max", "logo_path": "/skypuy7SXuugIQeYg0IglmzoKaS.png"}],
            "rent": [
                {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"},
                {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"},
            ],
            "buy": [
                {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"},
                {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"},
            ],
        },
        "PL": {
            "flatrate": [
                {"id": 1899, "name": "HBO Max", "logo_path": "/skypuy7SXuugIQeYg0IglmzoKaS.png"},
                {"id": 505, "name": "Player", "logo_path": "/8mtdz2Y3NW5NfiSZiBFhngFSy3S.png"},
            ],
            "rent": [
                {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"},
                {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"},
                {"id": 35, "name": "Rakuten TV", "logo_path": "/bZvc9dXrXNly7cA0V4D9pR84SqW.jpg"},
            ],
            "buy": [
                {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"},
                {"id": 35, "name": "Rakuten TV", "logo_path": "/bZvc9dXrXNly7cA0V4D9pR84SqW.jpg"},
            ],
        },
    },
    238: {  # The Godfather
        "US": {
            "flatrate": [{"id": 531, "name": "Paramount+", "logo_path": "/fi83B1oztoS47xxcemFdPMhIzK.jpg"}],
            "rent": [
                {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"},
                {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"},
            ],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
        "PL": {
            "flatrate": [{"id": 1773, "name": "SkyShowtime", "logo_path": "/ube1pVpP3FklRkeyQjlDkkC3tL2.png"}],
            "rent": [
                {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"},
                {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"},
            ],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
    },
    155: {  # The Dark Knight
        "US": {
            "flatrate": [{"id": 1899, "name": "HBO Max", "logo_path": "/skypuy7SXuugIQeYg0IglmzoKaS.png"}],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
        "PL": {
            "flatrate": [
                {"id": 1899, "name": "HBO Max", "logo_path": "/skypuy7SXuugIQeYg0IglmzoKaS.png"},
                {"id": 505, "name": "Player", "logo_path": "/8mtdz2Y3NW5NfiSZiBFhngFSy3S.png"},
            ],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
    },
    680: {  # Pulp Fiction
        "US": {
            "flatrate": [{"id": 1899, "name": "HBO Max", "logo_path": "/skypuy7SXuugIQeYg0IglmzoKaS.png"}],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
        "PL": {
            "flatrate": [{"id": 1773, "name": "SkyShowtime", "logo_path": "/ube1pVpP3FklRkeyQjlDkkC3tL2.png"}, {"id": 8, "name": "Netflix", "logo_path": "/rK1KljqmbvO9HQa1PBFLILWah72.png"}],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
    },
    550: {  # Fight Club
        "US": {
            "flatrate": [{"id": 15, "name": "Hulu", "logo_path": "/zxrVdFj005nzAcvfi42xqeBz2DY.jpg"}],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
        "PL": {
            "flatrate": [{"id": 337, "name": "Disney+", "logo_path": "/5eZ872CghnHFLB1j8grszbrx0dx.png"}],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
    },
    13: {  # Forrest Gump
        "US": {
            "flatrate": [{"id": 531, "name": "Paramount+", "logo_path": "/fi83B1oztoS47xxcemFdPMhIzK.jpg"}],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
        "PL": {
            "flatrate": [{"id": 1773, "name": "SkyShowtime", "logo_path": "/ube1pVpP3FklRkeyQjlDkkC3tL2.png"}, {"id": 8, "name": "Netflix", "logo_path": "/rK1KljqmbvO9HQa1PBFLILWah72.png"}],
            "rent": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}, {"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}],
            "buy": [{"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}],
        },
    },
    1171462: {  # Golden Kamuy
        "US": {"flatrate": [{"id": 8, "name": "Netflix", "logo_path": "/rK1KljqmbvO9HQa1PBFLILWah72.png"}]},
        "PL": {"flatrate": [{"id": 8, "name": "Netflix", "logo_path": "/rK1KljqmbvO9HQa1PBFLILWah72.png"}]},
    },
    581644: {  # The Misfits
        "US": {"flatrate": [{"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}]},
        "PL": {"flatrate": [{"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}]},
    },
    5: {  # Four Rooms
        "US": {"rent": [{"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}, {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}]},
        "PL": {"rent": [{"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}, {"id": 350, "name": "Apple TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png"}]},
    },
    8195: {  # Ronin
        "US": {"flatrate": [{"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}]},
        "PL": {"flatrate": [{"id": 119, "name": "Prime Video", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png"}]},
    },
    14: {  # American Beauty
        "US": {"flatrate": [{"id": 531, "name": "Paramount+", "logo_path": "/fi83B1oztoS47xxcemFdPMhIzK.jpg"}]},
        "PL": {"flatrate": [{"id": 1773, "name": "SkyShowtime", "logo_path": "/ube1pVpP3FklRkeyQjlDkkC3tL2.png"}]},
    },
}


def get_offline_vod(movie_id: int, title: str = "", lang: str = "PL") -> dict | None:
    """Return offline verified VOD providers for classic titles when TMDB API is offline or empty."""
    try:
        mid = int(movie_id)
    except (ValueError, TypeError):
        return None
    if mid not in OFFLINE_VOD_DATA:
        return None

    lang_upper = (lang or "PL").upper()
    region_code = "US" if lang_upper == "EN" else ("PL" if lang_upper == "PL" else "US")
    data_region = OFFLINE_VOD_DATA[mid].get(region_code) or OFFLINE_VOD_DATA[mid].get("PL") or OFFLINE_VOD_DATA[mid].get("US")
    if not data_region:
        return None

    justwatch_url = get_justwatch_url(title, lang=lang)

    flatrate = [_format_provider(p, title, justwatch_url, region_code) for p in data_region.get("flatrate", [])]
    rent = [_format_provider(p, title, justwatch_url, region_code) for p in data_region.get("rent", [])]
    buy = [_format_provider(p, title, justwatch_url, region_code) for p in data_region.get("buy", [])]

    all_providers = []
    seen = set()
    for p in (flatrate + rent + buy):
        if p["id"] not in seen:
            seen.add(p["id"])
            all_providers.append(p)

    return {
        "vod_flatrate": flatrate,
        "vod_rent": rent,
        "vod_buy": buy,
        "vod_providers": all_providers,
        "justwatch_url": justwatch_url,
    }


EMPTY_VOD = {"vod_flatrate": [], "vod_rent": [], "vod_buy": [], "vod_providers": [], "justwatch_url": None}


def fetch_vod_info(movie_id: int, lang: str = "PL", media_type: str = None, title: str = "") -> dict:
    """Lightweight VOD availability for list/grid badges: a single TMDB request, cached.

    Provider links are platform search URLs; exact deep links are only resolved by fetch_movie_details.
    """
    lang_code = (lang or "PL").upper()
    endpoint = "tv" if media_type == "tv" else "movie"
    key = f"vodinfo_{lang_code}_{endpoint}_{movie_id}"
    cached = cache.get(key)
    if cached is not None:
        return cached

    api_key = get_api_key()
    data = None
    if api_key:
        data = _tmdb_get(f"{BASE_URL}/{endpoint}/{movie_id}/watch/providers", {"api_key": api_key}, timeout=4)
    if not data or data.get("status_code") or "results" not in data:
        # Transient failure or no key: serve offline data but do not cache it.
        # live=False tells callers that compare availability over time (vod_alerts) to ignore this answer.
        fallback = dict(get_offline_vod(movie_id, title=title, lang=lang) or EMPTY_VOD)
        fallback["live"] = False
        return fallback

    region_code = i18n.lang_cfg(lang_code, "region")
    results = data.get("results", {})
    reg = results.get(region_code) or results.get("PL") or {}

    justwatch_url = reg.get("link") or (get_justwatch_url(title, lang=lang) if title else None)
    vod_flatrate = [_format_provider(p, title, justwatch_url, region_code, "flatrate") for p in reg.get("flatrate", [])]
    vod_rent = [_format_provider(p, title, justwatch_url, region_code, "rent") for p in reg.get("rent", [])]
    vod_buy = [_format_provider(p, title, justwatch_url, region_code, "buy") for p in reg.get("buy", [])]

    vod_list, seen = [], set()
    for p in vod_flatrate + vod_rent + vod_buy:
        if p["id"] not in seen:
            seen.add(p["id"])
            vod_list.append(p)

    if not vod_list:
        offline = get_offline_vod(movie_id, title=title, lang=lang)
        if offline:
            vod_flatrate, vod_rent = offline["vod_flatrate"], offline["vod_rent"]
            vod_buy, vod_list = offline["vod_buy"], offline["vod_providers"]

    info = {
        "vod_flatrate": vod_flatrate,
        "vod_rent": vod_rent,
        "vod_buy": vod_buy,
        "vod_providers": vod_list,
        "justwatch_url": justwatch_url,
    }
    cache.set(key, info, VOD_CACHE_TTL)
    return info
