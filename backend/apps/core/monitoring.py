"""Моніторинг: структуровані журнали (JSON), метрики у форматі Prometheus і стан залежностей.

- Кожен рядок журналу, записаний під час запиту, несе `request_id` (той самий, що в заголовку `X-Request-ID`
  і в тегу події Sentry): за ним знаходиться все, що сталося в одному запиті.
- `LOG_FORMAT=json` — один JSON-об'єкт на рядок: журнали Docker чи Grafana Loki розбирають поля без
  регулярних виразів. Типово JSON у production, звичайний текст у розробці.
- `/api/metrics/` — метрики для Prometheus або Grafana Cloud (безкоштовний тариф): кількість і тривалість запитів
  за маршрутом і статусом, стан PostgreSQL, аналітичної SQLite і Redis, давність останнього обміну з 1С.
  Доступ — за токеном `METRICS_TOKEN`; без токена метрики віддаються лише в режимі розробки.
- Під gunicorn кожен воркер — окремий процес: лічильники зводяться через каталог `PROMETHEUS_MULTIPROC_DIR`
  (його готує `gunicorn.conf.py`).
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.core.signals import request_finished
from django.db import connection, connections
from django.dispatch import receiver
from django.http import Http404, HttpRequest, HttpResponse
from django.views.decorators.http import require_GET
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest, multiprocess
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from prometheus_client.registry import Collector

#: identifier of the request being served; "-" outside requests (Celery, management commands)
request_id: ContextVar[str] = ContextVar("request_id", default="-")

#: fields that RequestLogMiddleware passes with `extra=` and the JSON formatter keeps as separate keys
EXTRA_FIELDS = ("method", "path", "status", "ms", "user")

REQUESTS = Counter(
    "cakeerp_http_requests_total",
    "Запити до API за маршрутом, методом і класом статусу",
    ["method", "route", "status"],
)
LATENCY = Histogram(
    "cakeerp_http_request_duration_seconds",
    "Тривалість запитів до API",
    ["method", "route"],
    buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 1, 1.5, 2.5, 5, 10),
)


@receiver(request_finished, dispatch_uid="monitoring_request_id_reset")
def _forget_request_id(**_: Any) -> None:
    """Скидає ідентифікатор після відповіді, а не в middleware: Django пише «Not Found» уже після нього."""
    request_id.set("-")


class RequestIdFilter(logging.Filter):
    """Додає `request_id` до кожного запису журналу (для текстового формату й для JSON)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = request_id.get()
        return True


class JsonFormatter(logging.Formatter):
    """Один JSON-об'єкт на рядок: час UTC, рівень, логер, повідомлення, `request_id`, поля запиту, виняток."""

    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", request_id.get()),
        }
        for field in EXTRA_FIELDS:
            if hasattr(record, field):
                data[field] = getattr(record, field)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


def route_of(request: HttpRequest) -> str:
    """Назва маршруту замість шляху: `/api/recipes/17/cost/` → `recipe-cost` (обмежена кількість міток)."""
    match = getattr(request, "resolver_match", None)
    return match.view_name if match and match.view_name else "unmatched"


def observe(request: HttpRequest, status: int, seconds: float) -> None:
    """Записує один запит у метрики."""
    route = route_of(request)
    REQUESTS.labels(request.method or "-", route, f"{status // 100}xx").inc()
    LATENCY.labels(request.method or "-", route).observe(seconds)


# ---- scrape-time gauges ---------------------------------------------------------------------------------------


def _probe(fn: Callable[[], object]) -> float:
    try:
        fn()
        return 1.0
    except Exception:  # a probe reports, never raises
        return 0.0


def _redis() -> None:
    import redis

    redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_timeout=2).ping()


class StateCollector(Collector):
    """Показники, які рахуються в момент збору: стан залежностей, обмін з 1С, версія коду.

    Це колектор, а не `Gauge`: у режимі кількох процесів `Gauge` пише значення у файли воркерів, а тут вони
    потрібні лише на один збір.
    """

    def collect(self) -> Iterator[GaugeMetricFamily]:
        from apps.integration_1c.models import ExchangeLog

        up = GaugeMetricFamily("cakeerp_dependency_up", "Залежність доступна (1) чи ні (0)", labels=["dependency"])
        up.add_metric(["postgres"], _probe(lambda: connection.cursor().execute("SELECT 1")))
        up.add_metric(["analytics"], _probe(lambda: connections["analytics"].cursor().execute("SELECT 1")))
        up.add_metric(["redis"], _probe(_redis))
        yield up

        last = (
            ExchangeLog.objects.filter(direction="IMPORT")
            .exclude(status="DRY_RUN")
            .order_by("-started_at")
            .values_list("started_at", "status")
            .first()
        )
        yield GaugeMetricFamily(
            "cakeerp_1c_last_import_age_seconds",
            "Секунд від останнього завантаження з 1С (-1: ще не було)",
            value=time.time() - last[0].timestamp() if last else -1,
        )
        yield GaugeMetricFamily(
            "cakeerp_1c_last_import_ok",
            "Останнє завантаження з 1С без помилок (1) чи ні (0)",
            value=1 if last and last[1] == "OK" else 0,
        )
        info = GaugeMetricFamily("cakeerp_build_info", "Версія коду, що працює", labels=["commit"])
        info.add_metric([os.environ.get("GIT_COMMIT", "dev")[:12]], 1)
        yield info


def _authorized(request: HttpRequest) -> bool:
    token: str = getattr(settings, "METRICS_TOKEN", "")
    if not token:
        return bool(settings.DEBUG)
    sent = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(sent.encode(), token.encode())


@require_GET
def metrics(request: HttpRequest) -> HttpResponse:
    """Метрики у текстовому форматі Prometheus (`Authorization: Bearer <METRICS_TOKEN>`)."""
    if not _authorized(request):
        raise Http404  # the endpoint is not advertised: no hint that it exists
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        app = CollectorRegistry()
        multiprocess.MultiProcessCollector(app)
        body = generate_latest(app)
    else:
        from prometheus_client import REGISTRY

        body = generate_latest(REGISTRY)
    state = CollectorRegistry()
    state.register(StateCollector())
    body += generate_latest(state)
    return HttpResponse(body, content_type=CONTENT_TYPE_LATEST)
