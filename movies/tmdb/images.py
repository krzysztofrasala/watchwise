"""TMDB image URL helpers."""
from __future__ import annotations

IMAGE_BASE_URL = "https://image.tmdb.org/t/p"
DEFAULT_POSTER = "https://images.unsplash.com/photo-1489599849927-2ee91cede3ba?q=80&w=500&auto=format&fit=crop"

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
