"""Журнал запитів: кожен запит до API отримує ідентифікатор і рядок у журналі з часом виконання.

Ідентифікатор повертається в заголовку `X-Request-ID`: за ним рядок журналу (і подію в Sentry) легко знайти,
коли користувач повідомляє про помилку. Повільні запити пишуться як WARNING. Ідентифікатор потрапляє в кожен
рядок журналу цього запиту й у тег Sentry, а сам запит — у метрики Prometheus (apps/core/monitoring.py).
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Callable

import sentry_sdk
from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils import translation
from django.utils.encoding import escape_uri_path

from .errors import wants_json
from .monitoring import observe
from .monitoring import request_id as current_request_id

log = logging.getLogger("apps.request")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
#: health checks and metric scrapes arrive every few seconds: they would bury everything else
SKIP_PATHS = ("/api/health/", "/api/metrics/")


class RequestLogMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self.slow_ms: int = getattr(settings, "SLOW_REQUEST_MS", 1000)

    def __call__(self, request: HttpRequest) -> HttpResponse:
        incoming = request.headers.get("X-Request-ID", "")
        # an id from the proxy is kept only if it is harmless to print into a log line
        request_id = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex[:12]
        current_request_id.set(request_id)  # reset by the request_finished signal (apps/core/monitoring.py)
        if sentry_sdk.get_client().is_active():
            sentry_sdk.set_tag("request_id", request_id)
        started = time.monotonic()
        response = self.get_response(request)
        response["X-Request-ID"] = request_id
        if request.path.startswith("/api/") and request.path not in SKIP_PATHS:
            seconds = time.monotonic() - started
            ms = int(seconds * 1000)
            observe(request, response.status_code, seconds)
            # DRF authenticates inside the view and copies the JWT user onto this request
            user = getattr(getattr(request, "user", None), "pk", None)
            level = logging.WARNING if ms >= self.slow_ms or response.status_code >= 500 else logging.INFO
            path = escape_uri_path(request.path)  # the decoded path may hold line breaks: never print it raw
            log.log(
                level,
                "%s %s %s %dms user=%s id=%s",
                request.method,
                path,
                response.status_code,
                ms,
                user or "-",
                request_id,
                extra={
                    "method": request.method,
                    "path": path,
                    "status": response.status_code,
                    "ms": ms,
                    "user": user,
                    "request_id": request_id,
                },
            )
        return response


class UserLanguageMiddleware:
    """Мова серверних сторінок (адмінка, сторінки цеху) для користувача, що увійшов, — з його профілю.

    API бере мову з Accept-Language, який надсилає фронтенд за перемикачем UA/EN. Серверні HTML-сторінки
    браузер відкриває з власним Accept-Language (часто англійським), тому адмінка вмикалась англійською.
    Для користувача, що увійшов, тут діє мова з профілю; анонімні сторінки (вхід, відновлення пароля) —
    як і раніше, за мовою браузера.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user = getattr(request, "user", None)
        if wants_json(request) or user is None or not user.is_authenticated:
            return self.get_response(request)
        codes = {code for code, _name in settings.LANGUAGES}
        lang = getattr(user, "language", "")
        lang = lang if lang in codes else settings.LANGUAGE_CODE
        request.LANGUAGE_CODE = lang
        with translation.override(lang):
            response = self.get_response(request)
            if hasattr(response, "render") and not getattr(response, "is_rendered", True):
                response.render()  # a TemplateResponse renders later: render it in this language
        response["Content-Language"] = lang
        return response
