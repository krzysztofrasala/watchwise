from django.shortcuts import render

from .common import get_base_context


def _render(request, status, title, text):
    try:
        ctx = get_base_context(request)
    except Exception:  # never let the error page itself fail
        ctx = {"current_lang": "PL"}
    ctx.update({"error_status": status, "error_title": title, "error_text": text})
    return render(request, "error.html", ctx, status=status)


def not_found(request, exception=None):
    return _render(request, 404, "404", "Nie ma takiej strony.")


def server_error(request):
    return _render(request, 500, "500", "Coś poszło nie tak. Spróbuj ponownie za chwilę.")
