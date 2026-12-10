"""Signed-cookie sessions with a size guard.

Why: Render's free tier has an ephemeral disk, so DB-backed sessions (watchlists, ratings, profiles) vanished
whenever the instance slept or redeployed. A signed cookie keeps the data in the user's browser instead.

Browsers drop cookies above ~4096 bytes, which would silently lose the whole profile. So before the cookie is
written we shrink it: first drop disposable caches (VOD alert badge/snapshot); if it is still too big we keep
the previous cookie untouched and flag `overflow` so the user is told (see SessionOverflowMiddleware).
"""
from django.contrib.sessions.backends import signed_cookies

MAX_COOKIE_BYTES = 3800  # safety margin under the 4096-byte browser limit (cookie name + attributes count too)
_DISPOSABLE_PROFILE_KEYS = ("vod_seen",)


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

    def _get_session_key(self):
        key = super()._get_session_key()
        if len(key) <= MAX_COOKIE_BYTES:
            return key
        self._prune()
        key = super()._get_session_key()
        if len(key) <= MAX_COOKIE_BYTES or not self._session_key:
            return key
        self.overflow = True
        return self._session_key  # keep the last cookie that fit
