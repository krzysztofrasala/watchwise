"""Signed-cookie sessions with a size guard.

Why: Render's free tier has an ephemeral disk, so DB-backed sessions (watchlists, ratings, profiles) vanished
whenever the instance slept or redeployed. A signed cookie keeps the data in the user's browser instead.

Browsers drop cookies above ~4096 bytes, which would silently lose the whole profile. So before the cookie is
written we shrink it: first drop disposable caches (VOD alert badge/snapshot); if it is still too big we keep
the previous cookie untouched and flag `overflow` so the user is told (see SessionOverflowMiddleware).
Bulk changes (import, transfer, shared lists) check `fits()` first and roll back with snapshot/restore,
so they either apply completely or not at all.
"""
import copy

from django.contrib.sessions.backends import signed_cookies
from django.core import signing

MAX_COOKIE_BYTES = 3800  # safety margin under the 4096-byte browser limit (cookie name + attributes count too)
_DISPOSABLE_PROFILE_KEYS = ("vod_seen",)
_PROFILE_KEYS = ("profiles", "active_profile")
_SALT = "django.contrib.sessions.backends.signed_cookies"


class SessionStore(signed_cookies.SessionStore):
    overflow = False

    def _prune(self) -> None:
        self._session.pop("vod_alerts_badge", None)
        profiles = self._session.get("profiles")
        if isinstance(profiles, dict):
            for profile in profiles.values():
                if isinstance(profile, dict):
                    for key in _DISPOSABLE_PROFILE_KEYS:
                        profile.pop(key, None)

    def _encode(self, data) -> str:
        return signing.dumps(data, compress=True, salt=_SALT, serializer=self.serializer)

    def fits(self) -> bool:
        """Would the current data fit in the cookie (after dropping disposable caches)?"""
        if len(self._encode(self._session)) <= MAX_COOKIE_BYTES:
            return True
        self._prune()
        return len(self._encode(self._session)) <= MAX_COOKIE_BYTES

    def _get_session_key(self):
        key = self._encode(self._session)
        if len(key) <= MAX_COOKIE_BYTES:
            return key
        self._prune()
        key = self._encode(self._session)
        if len(key) <= MAX_COOKIE_BYTES:
            return key
        self.overflow = True
        if self._session_key:
            return self._session_key  # keep the last cookie that fit
        # A brand-new session has no earlier cookie: keep settings (language etc.) but never send a cookie the
        # browser would drop, which would also lose those settings.
        return self._encode({k: v for k, v in self._session.items() if k not in _PROFILE_KEYS})


def snapshot(session) -> dict:
    """Deep copy of the session data, to roll back a change that would not fit (see restore)."""
    return copy.deepcopy(dict(session.items()))


def restore(session, saved: dict) -> None:
    """Put back a snapshot and leave the cookie untouched for this response."""
    session.clear()
    session.update(saved)
    session.modified = False


def fits(session) -> bool:
    check = getattr(session, "fits", None)
    return True if check is None else bool(check())
