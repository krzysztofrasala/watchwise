"""Move your profile to another device of yours with a short one-time code / QR code."""

import json

from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .. import i18n, profiles, sessions, transfer
from .common import get_base_context, rate_limited

CREATE_LIMIT = 10      # codes created ...
LOOKUP_LIMIT = 30      # code lookups / confirmations (8 random characters: guessing is hopeless at this rate)
WINDOW = 60 * 60       # ... per hour per client


def _summary(data: dict) -> dict:
    return {
        "name": data.get("name", ""),
        "watchlist": len(data.get("watchlist", [])),
        "watched": len(data.get("watched", [])),
        "ratings": len(data.get("ratings", {})),
    }


@require_GET
def transfer_page(request):
    """Both directions on one page: show a code for this device / enter a code from another one."""
    ctx = get_base_context(request)
    raw = request.GET.get("code")
    if raw:
        if rate_limited(request, "transfer", LOOKUP_LIMIT, WINDOW):
            return HttpResponse("Too many requests. Please try again later.", status=429)
        code = transfer.normalize_code(raw)
        if code:
            return redirect("transfer_detail", code=code)
        ctx["code_error"] = True
    ctx["profile_empty"] = transfer.is_empty(transfer.snapshot(request.session))
    return render(request, "movies/transfer.html", ctx)


@require_POST
def transfer_create(request):
    """Snapshot the active profile and show its code (HTMX fragment)."""
    ctx = get_base_context(request)
    if rate_limited(request, "transfer_create", CREATE_LIMIT, WINDOW):
        return HttpResponse("Too many requests. Please try again later.", status=429)
    data = transfer.snapshot(request.session)
    if transfer.is_empty(data):
        ctx["nothing_to_transfer"] = True
    else:
        code = transfer.store(data)
        ctx.update({
            "code": transfer.format_code(code),
            "transfer_url": request.build_absolute_uri(reverse("transfer_detail", args=[code])),
            "minutes": transfer.TTL_SECONDS // 60,
            "summary": _summary(data),
        })
    return render(request, "movies/partials/transfer_code.html", ctx)


@require_GET
def transfer_detail(request, code):
    """Preview what the code carries; nothing is consumed or changed here."""
    ctx = get_base_context(request)
    if rate_limited(request, "transfer", LOOKUP_LIMIT, WINDOW):
        return HttpResponse("Too many requests. Please try again later.", status=429)
    clean = transfer.normalize_code(code)
    data = transfer.peek(clean) if clean else None
    if not data:
        return render(request, "movies/transfer_detail.html", {**ctx, "invalid": True}, status=404)
    ctx.update({"code": clean, "summary": _summary(data)})
    return render(request, "movies/transfer_detail.html", ctx)


@require_POST
def transfer_accept(request, code):
    """Consume the code and merge the profile into this device's active profile."""
    ctx = get_base_context(request)
    if rate_limited(request, "transfer", LOOKUP_LIMIT, WINDOW):
        return HttpResponse("Too many requests. Please try again later.", status=429)
    clean = transfer.normalize_code(code)
    data = transfer.peek(clean) if clean else None
    if not data:
        return render(request, "movies/partials/transfer_result.html", {**ctx, "expired": True})
    # Try the merge first: the code is used up only once the merged profile fits in the cookie.
    saved = sessions.snapshot(request.session)
    added = profiles.merge_profile_data(request.session, data)
    if not sessions.fits(request.session):
        sessions.restore(request.session, saved)
        response = render(request, "movies/partials/transfer_result.html", {**ctx, "storage_full": True})
        response["HX-Trigger"] = json.dumps({
            "showToast": {"title": i18n.t("toast_storage_full", ctx["current_lang"]), "type": "error"},
        })
        return response
    if not transfer.consume(clean):  # used or expired in the meantime
        sessions.restore(request.session, saved)
        return render(request, "movies/partials/transfer_result.html", {**ctx, "expired": True})
    request.session.modified = True
    ctx = get_base_context(request)  # counters changed
    ctx["added"] = added
    response = render(request, "movies/partials/transfer_result.html", ctx)
    lang = ctx["current_lang"]
    response["HX-Trigger"] = json.dumps({
        "showToast": {"title": i18n.t("transfer_done_toast", lang), "type": "success"},
        "watchlistChanged": {"count": ctx["watchlist_count"]},
    })
    return response
