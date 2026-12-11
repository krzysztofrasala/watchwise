"""TMDB integration, split by concern.

client     HTTP transport, circuit breaker, caching helpers
images     image URL builders
providers  VOD services, deep links, offline data, availability
details    single-title details, localized basics, similar titles
lists      search, person credits, trending, upcoming

Everything is re-exported here, so callers keep using ``tmdb.fetch_vod_info(...)`` and tests can patch
``movies.tmdb.<name>``. Note: a patch on this namespace affects callers that go through ``tmdb.<name>``
(the rest of the app), not calls made between the submodules themselves.
"""
from .client import (
    BASE_URL,
    get_session,
    VOD_CACHE_TTL,
    DETAILS_CACHE_TTL,
    LIST_CACHE_TTL,
    _ttl_cached,
    _CIRCUIT_BREAKER_SECONDS,
    _tmdb_get_curl,
    _tmdb_get_requests,
    _tmdb_get,
    _http_get_text,
    get_api_key,
    _tmdb_get_cached,
)
from .images import (
    IMAGE_BASE_URL,
    DEFAULT_POSTER,
    get_poster_url,
    get_backdrop_url,
    get_profile_url,
    get_provider_logo_url,
)
from .providers import (
    KNOWN_PROVIDERS,
    SUPPORTED_VOD_SERVICES,
    get_supported_vod_services,
    get_provider_direct_url,
    get_justwatch_url,
    get_search_deeplinks,
    get_direct_provider_links,
    _scrape_direct_provider_links,
    _format_provider,
    OFFLINE_VOD_DATA,
    get_offline_vod,
    EMPTY_VOD,
    fetch_vod_info,
)
from .details import (
    _fetch_movie_details_uncached,
    fetch_movie_details,
    LOCALIZED_BASICS_TTL,
    _needs_title_fallback,
    apply_title_fallback,
    fetch_localized_basics,
    fetch_similar_movies,
)
from .lists import (
    search_tmdb_multi,
    TMDB_GENRE_IDS,
    search_person_movies,
    fetch_trending,
    fetch_upcoming,
)

__all__ = [
    "BASE_URL",
    "get_session",
    "VOD_CACHE_TTL",
    "DETAILS_CACHE_TTL",
    "LIST_CACHE_TTL",
    "_ttl_cached",
    "_CIRCUIT_BREAKER_SECONDS",
    "_tmdb_get_curl",
    "_tmdb_get_requests",
    "_tmdb_get",
    "_http_get_text",
    "get_api_key",
    "_tmdb_get_cached",
    "IMAGE_BASE_URL",
    "DEFAULT_POSTER",
    "get_poster_url",
    "get_backdrop_url",
    "get_profile_url",
    "get_provider_logo_url",
    "KNOWN_PROVIDERS",
    "SUPPORTED_VOD_SERVICES",
    "get_supported_vod_services",
    "get_provider_direct_url",
    "get_justwatch_url",
    "get_search_deeplinks",
    "get_direct_provider_links",
    "_scrape_direct_provider_links",
    "_format_provider",
    "OFFLINE_VOD_DATA",
    "get_offline_vod",
    "EMPTY_VOD",
    "fetch_vod_info",
    "_fetch_movie_details_uncached",
    "fetch_movie_details",
    "LOCALIZED_BASICS_TTL",
    "_needs_title_fallback",
    "apply_title_fallback",
    "fetch_localized_basics",
    "fetch_similar_movies",
    "search_tmdb_multi",
    "TMDB_GENRE_IDS",
    "search_person_movies",
    "fetch_trending",
    "fetch_upcoming",
]
