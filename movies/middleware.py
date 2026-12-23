"""Keeps per-language HTML from being reused across language switches.

The UI language lives in the session, so the same URL renders differently per user. Without explicit
headers, browsers (back/forward cache, HTTP cache) and the service worker can keep showing a page in the
previously selected language.
"""
from __future__ import annotations

import json
import os

LANG_COOKIE = "ww_lang"

# Content-Security-Policy. Scripts must stay 'unsafe-inline' (inline handlers/blocks and HTMX-swapped partials
# are used throughout), so this does not stop XSS by itself; it does stop data leaving to other origins,
# plugins, framing by other sites and <base>/form hijacking. Set DJANGO_CSP_REPORT_ONLY=1 to only report.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data: https://image.tmdb.org https://images.unsplash.com https://img.youtube.com",
    "frame-src https://www.youtube.com https://www.youtube-nocookie.com",
    "connect-src 'self'",
    "manifest-src 'self'",
    "worker-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'self'",
])


class LanguageCacheMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        csp_header = "Content-Security-Policy-Report-Only" if os.environ.get("DJANGO_CSP_REPORT_ONLY") == "1" else "Content-Security-Policy"
        response.setdefault(csp_header, CSP)
        path = request.path
        ctype = response.get("Content-Type", "")
        if path.startswith(("/static/", "/sw.js", "/manifest")) or not ctype.startswith(("text/html", "application/json")):
            return response
        # Language-dependent response: never serve it from a shared/stale HTTP cache without revalidation.
        response["Cache-Control"] = "private, no-cache, max-age=0"
        response["Vary"] = "Cookie" if not response.get("Vary") else response["Vary"] + ", Cookie"
        session = getattr(request, "session", None)
        lang = (session.get("lang") if session is not None else None) or "PL"
        response["X-App-Lang"] = str(lang).upper()
        return response


class SessionOverflowMiddleware:
    """Placed above SessionMiddleware: tells the user when their data no longer fits in the session cookie.

    The change was not stored, so success signals of the view must not reach the page: other HX-Trigger events
    (e.g. a new watchlist count) are dropped, JSON bodies get "saved": false and the page reloads to show the
    real state (see the sessionOverflow listener in base.html).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        session = getattr(request, "session", None)
        if session is not None and getattr(session, "overflow", False):
            from . import i18n

            lang = session.get("lang") or "PL"
            message = i18n.t("toast_storage_full", lang)
            response["HX-Trigger"] = json.dumps({
                "showToast": {"title": message, "type": "error"},
                "sessionOverflow": {},
            })
            response["X-Session-Overflow"] = "1"
            if response.get("Content-Type", "").startswith("application/json") and not response.streaming:
                try:
                    body = json.loads(response.content or b"{}")
                except ValueError:
                    body = None
                if isinstance(body, dict):
                    body.update({"saved": False, "error": "storage_full", "message": message})
                    response.content = json.dumps(body).encode("utf-8")
        return response
