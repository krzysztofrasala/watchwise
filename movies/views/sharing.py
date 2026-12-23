"""Shared lists: create a link to the watchlist, view a shared list, copy it into your own watchlist."""

import json
from urllib.parse import urlencode

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .. import i18n, profiles, sessions, sharing, tmdb
from .common import (
    enrich_movie_with_user_vod,
    get_base_context,
    prepare_movie_item,
    rate_limited,
    resolve_movies,
)

SHARED_VIEW_LIMIT = 30      # views of shared links ...
SHARED_VIEW_WINDOW = 60 * 60  # ... per hour per client (each view can trigger TMDB lookups)


def _shared_items(request, movie_ids: list[int], lang: str) -> list[dict]:
    """Card data for the ids that can still be resolved, with the viewer's own VOD availability and list state."""
    resolved = resolve_movies(movie_ids, lang)
    my_subs = profiles.get_active_vod_subscriptions(request.session)
    watchlist = set(profiles.get_active_watchlist(request.session))
    watched = set(profiles.get_active_watched(request.session))
    items = []
    for mid in movie_ids:
        movie = resolved.get(mid)
        if not movie:
            continue
        prepare_movie_item(movie, lang=lang)
        enrich_movie_with_user_vod(movie, my_subs)
        movie["is_in_watchlist"] = mid in watchlist
        movie["is_watched"] = mid in watched
        items.append(movie)
    return items


def _preview(request, items: list[dict], total: int, list_name: str, lang: str) -> dict:
    """Open Graph data so a pasted link unfurls as a card (title, first titles, first poster) in messengers."""
    title = list_name or i18n.t("shared_default_title", lang)
    names = ", ".join(m["title"] for m in items[:4] if m.get("title"))
    description = f'{i18n.t("shared_total", lang)}: {total}' + (f" — {names}" if names else "")
    poster = next((m["poster_path"] for m in items if m.get("poster_path")), None)
    image = tmdb.get_poster_url(poster, "w500") if poster else request.build_absolute_uri(static("icons/icon-512.png"))
    return {
        "og_title": title,
        "og_description": description,
        "og_image": image,
        "og_url": request.build_absolute_uri(request.path) + ("?" + urlencode({"n": list_name}) if list_name else ""),
    }


@require_GET
def share_modal(request):
    """Modal with the link to the active profile's watchlist."""
    ctx = get_base_context(request)
    token, dropped = sharing.encode_ids(profiles.get_active_watchlist(request.session))
    share_url = ""
    if token:
        share_url = request.build_absolute_uri(reverse("shared_list", args=[token]))
        name = sharing.clean_name(ctx["active_profile"])
        if name and ctx["active_profile"] != profiles.DEFAULT_PROFILE_NAME:
            share_url += "?" + urlencode({"n": name})
    ctx.update({
        "share_url": share_url,
        "share_count": len(token.split(".")) if token else 0,
        "share_dropped": dropped,
        "share_max": sharing.MAX_SHARED_TITLES,
    })
    return render(request, "movies/partials/share_modal.html", ctx)


@require_GET
def shared_list(request, token):
    movie_ids = sharing.decode_token(token)
    if not movie_ids:
        ctx = get_base_context(request)
        return render(request, "movies/shared_list.html", {**ctx, "invalid": True}, status=404)
    if rate_limited(request, "shared", SHARED_VIEW_LIMIT, SHARED_VIEW_WINDOW):
        return HttpResponse("Too many requests. Please try again later.", status=429)

    ctx = get_base_context(request)
    lang = ctx["current_lang"]
    items = _shared_items(request, movie_ids, lang)
    list_name = sharing.clean_name(request.GET.get("n"))
    ctx.update(_preview(request, items, len(movie_ids), list_name, lang))
    ctx.update({
        "token": token,
        "list_name": list_name,
        "movies": items,
        "total": len(movie_ids),
        "unavailable": len(movie_ids) - len(items),
        "new_count": sum(1 for m in items if not m["is_in_watchlist"] and not m["is_watched"]),
    })
    return render(request, "movies/shared_list.html", ctx)


@require_POST
def import_shared(request, token):
    """Copy the shared titles that resolve and are not yet saved or watched into the active watchlist."""
    movie_ids = sharing.decode_token(token)
    if not movie_ids:
        raise Http404("Invalid shared list")
    lang = i18n.get_lang(request.session)
    have = set(profiles.get_active_watchlist(request.session)) | set(profiles.get_active_watched(request.session))
    candidates = [mid for mid in movie_ids if mid not in have]
    importable = [mid for mid in candidates if mid in resolve_movies(candidates, lang)]
    saved = sessions.snapshot(request.session)
    added, count = profiles.add_watchlist_items(request.session, importable)
    if added and not sessions.fits(request.session):
        sessions.restore(request.session, saved)
        ctx = get_base_context(request)
        ctx.update({"imported": 0, "token": token, "storage_full": True})
        response = render(request, "movies/partials/shared_import_result.html", ctx)
        response["HX-Trigger"] = json.dumps({"showToast": {"title": i18n.t("toast_storage_full", lang), "type": "error"}})
        return response
    request.session.modified = True

    ctx = get_base_context(request)
    ctx.update({"imported": added, "token": token})
    response = render(request, "movies/partials/shared_import_result.html", ctx)
    message = i18n.t("shared_import_done", lang).replace("{n}", str(added)) if added else i18n.t("shared_import_none", lang)
    response["HX-Trigger"] = json.dumps({
        "showToast": {"title": message, "type": "success" if added else "info"},
        "watchlistChanged": {"count": count},
    })
    return response
