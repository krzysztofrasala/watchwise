from __future__ import annotations
import os
import hashlib
import json
import re
import html
import base64
import subprocess
import sys
import time
import logging
import urllib.parse
from urllib.parse import quote
from functools import wraps
import requests
from django.core.cache import cache
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from . import i18n

logger = logging.getLogger(__name__)

BASE_URL = "https://api.themoviedb.org/3"
IMAGE_BASE_URL = "https://image.tmdb.org/t/p"
DEFAULT_POSTER = "https://images.unsplash.com/photo-1489599849927-2ee91cede3ba?q=80&w=500&auto=format&fit=crop"

_session: requests.Session | None = None


def get_session() -> requests.Session:
    """Thread-safe connection pooling session for TMDB requests."""
    global _session
    if _session is None:
        _session = requests.Session()
        retries = Retry(
            total=3,
            backoff_factor=0.3,
            status_forcelist=[429, 500, 502, 503, 504],
            raise_on_status=False
        )
        adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=retries)
        _session.mount("https://", adapter)
        _session.mount("http://", adapter)
    return _session


VOD_CACHE_TTL = 60 * 60 * 6  # provider availability changes slowly
DETAILS_CACHE_TTL = 60 * 60 * 6
LIST_CACHE_TTL = 60 * 20  # trending/upcoming/search lists: fresh enough, saves TMDB round trips


def _ttl_cached(ttl: int):
    """Cache a list-returning function in the Django cache; empty results (failures) are never stored."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            raw = f"{func.__name__}|{args}|{sorted(kwargs.items())}"
            key = "tmdblist_" + hashlib.md5(raw.encode('utf-8')).hexdigest()
            cached = cache.get(key)
            if cached is not None:
                return cached
            result = func(*args, **kwargs)
            if result:
                cache.set(key, result, ttl)
            return result
        return wrapper
    return decorator


_tmdb_unreachable_until: float = 0.0
_CIRCUIT_BREAKER_SECONDS = 15.0


def _tmdb_get_curl(url: str, params: dict, timeout: int) -> dict | None:
    query_str = "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
    full_url = f"{url}?{query_str}"
    try:
        # Pass URL via stdin (--config -) so api_key is not exposed in process table (ps aux)
        proc = subprocess.run(
            ["curl", "-s", "--max-time", str(timeout), "--config", "-"],
            input=f'url = "{full_url}"\n',
            capture_output=True,
            text=True,
            timeout=timeout + 1
        )
        if proc.returncode == 0 and proc.stdout:
            data = json.loads(proc.stdout)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def _tmdb_get_requests(url: str, params: dict, timeout: int) -> dict | None:
    try:
        res = get_session().get(url, params=params, timeout=timeout)
        # 404 bodies carry TMDB's status_code, which callers use to detect "not a movie"
        if res.status_code in (200, 404):
            data = res.json()
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def _tmdb_get(url: str, params: dict, timeout: int = 4) -> dict | None:
    """Execute a TMDB request with a short circuit breaker for offline/unreachable states.

    curl goes first on macOS to avoid LibreSSL TLS renegotiation hangs; everywhere else the pooled
    requests session is much cheaper than forking a process per call.
    """
    global _tmdb_unreachable_until
    if time.monotonic() < _tmdb_unreachable_until:
        return None

    attempts = (_tmdb_get_curl, _tmdb_get_requests) if sys.platform == "darwin" else (_tmdb_get_requests, _tmdb_get_curl)
    for attempt in attempts:
        data = attempt(url, params, timeout)
        if data is not None:
            _tmdb_unreachable_until = 0.0
            return data

    _tmdb_unreachable_until = time.monotonic() + _CIRCUIT_BREAKER_SECONDS
    return None


def _http_get_text(url: str, timeout: int = 8) -> str:
    """Fetch a page as text (same macOS/curl vs requests policy as _tmdb_get)."""
    if time.monotonic() < _tmdb_unreachable_until:
        return ""

    def _curl() -> str:
        proc = subprocess.run(
            ["curl", "--compressed", "-s", "--connect-timeout", "4", "-m", str(timeout), "--config", "-"],
            input=f'url = "{url}"\n',
            capture_output=True,
            text=True
        )
        return proc.stdout if proc.returncode == 0 else ""

    def _requests() -> str:
        res = get_session().get(url, timeout=timeout)
        return res.text if res.status_code == 200 else ""

    attempts = (_curl, _requests) if sys.platform == "darwin" else (_requests, _curl)
    for attempt in attempts:
        try:
            text = attempt()
            if text:
                return text
        except Exception:
            continue
    return ""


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


def get_api_key() -> str:
    return os.getenv("TMDB_API_KEY", "").strip()

def get_poster_url(poster_path: str | None, size: str = "w342") -> str:
    if not poster_path:
        return DEFAULT_POSTER
    if poster_path.startswith("http"):
        return poster_path
    return f"{IMAGE_BASE_URL}/{size}{poster_path}"

def get_backdrop_url(backdrop_path: str | None, size: str = "w1280") -> str:
    if not backdrop_path:
        return ""
    if backdrop_path.startswith("http"):
        return backdrop_path
    return f"{IMAGE_BASE_URL}/{size}{backdrop_path}"

def get_profile_url(profile_path: str | None, size: str = "w185") -> str:
    if not profile_path:
        return "https://images.unsplash.com/photo-1534528741775-53994a69daeb?q=80&w=200&auto=format&fit=crop"
    if profile_path.startswith("http"):
        return profile_path
    return f"{IMAGE_BASE_URL}/{size}{profile_path}"

def get_provider_logo_url(logo_path: str | None, size: str = "w92") -> str:
    if not logo_path:
        return ""
    if logo_path.startswith("http"):
        return logo_path
    return f"{IMAGE_BASE_URL}/{size}{logo_path}"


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


def _tmdb_get_cached(url: str, params: dict, ttl: int = 3600, timeout: int = 4) -> dict | None:
    """_tmdb_get with a Django-cache layer keyed on url+params (api_key excluded). Failures are never cached."""
    safe = {k: v for k, v in params.items() if k != "api_key"}
    key = "tmdbget_" + hashlib.md5(f"{url}|{sorted(safe.items())}".encode("utf-8")).hexdigest()
    hit = cache.get(key)
    if hit is not None:
        return hit
    data = _tmdb_get(url, params, timeout=timeout)
    if data:
        cache.set(key, data, ttl)
    return data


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

