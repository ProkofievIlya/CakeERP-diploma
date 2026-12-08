"""Власні сторінки помилок 404 і 500.

Запит до API (шлях /api/…, крім серверних сторінок цеху й відновлення пароля) отримує JSON у тому ж
вигляді, що й інші помилки API (`{"detail": "..."}`), браузер — сторінку в стилі CakeERP.
Сторінка 500 не звертається до бази й не потребує контекстних процесорів: вона має відкритися, навіть коли
впала сама база.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.template import loader
from django.utils.translation import gettext as _

HTML_UNDER_API = ("/api/workshop/", "/api/account/", "/api/docs/")


def wants_json(request: HttpRequest) -> bool:
    """Чи відповідати JSON: шляхи API, крім серверних HTML-сторінок під /api/."""
    p = request.path
    return p.startswith("/api/") and not p.startswith(HTML_UNDER_API)


def page_not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    if wants_json(request):
        return JsonResponse({"detail": _("Не знайдено.")}, status=404)
    body = loader.get_template("errors/404.html").render({"path": request.path}, request)
    return HttpResponse(body, status=404)


def server_error(request: HttpRequest) -> HttpResponse:
    if wants_json(request):
        return JsonResponse({"detail": _("Внутрішня помилка сервера. Спробуйте пізніше.")}, status=500)
    body = loader.get_template("errors/500.html").render({})
    return HttpResponse(body, status=500)
