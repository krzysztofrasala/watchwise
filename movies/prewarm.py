"""Warm the TMDB caches in the background right after the server starts.

Render's free tier sleeps and then boots with an empty in-memory cache; the first visitor would wait ~1 s
(40 TMDB calls) for the home page. Rendering the home page once for an anonymous visitor fills the same caches
that real requests use, so the first real visit is served warm.
"""
import logging
import os
import sys
import threading

logger = logging.getLogger(__name__)


def should_prewarm(argv=None, environ=None) -> bool:
    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ
    flag = environ.get("WW_PREWARM")
    if flag is not None:
        return flag.lower() in ("1", "true", "yes")
    return bool(argv) and "gunicorn" in os.path.basename(argv[0])


def warm() -> None:
    from django.test import RequestFactory

    from .sessions import SessionStore
    from .views import catalog

    try:
        request = RequestFactory().get("/")
        request.session = SessionStore()
        catalog.index(request)
        logger.info("prewarm: home page cache filled")
    except Exception:  # warming is best effort and must never take the server down
        logger.exception("prewarm failed")


def start_in_background() -> None:
    threading.Thread(target=warm, name="ww-prewarm", daemon=True).start()
