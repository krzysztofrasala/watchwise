"""TMDB HTTP plumbing: session, curl/requests transport, circuit breaker, cache helpers."""
from __future__ import annotations
import os
import hashlib
import json
import subprocess
import sys
import time
import logging
from urllib.parse import quote
from functools import wraps
import requests
from django.core.cache import cache
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

BASE_URL = "https://api.themoviedb.org/3"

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


def get_api_key() -> str:
    return os.getenv("TMDB_API_KEY", "").strip()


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
