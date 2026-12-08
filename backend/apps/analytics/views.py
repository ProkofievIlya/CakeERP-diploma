"""API аналітики: зміни цін і собівартості, історія цін і собівартості, стан баз даних."""

from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import connection, connections
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import api_view, permission_classes, renderer_classes
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from apps.catalog.models import Ingredient
from apps.core.cache import cached
from apps.core.export import renderers
from apps.core.permissions import perm_required
from apps.core.typing import request_user
from apps.recipes.calc import change_pct, q
from apps.recipes.selectors import recipes_for

from . import explain, exports, reports
from .routers import DB
from .serializers import CostExplainSerializer, SupplierHistorySerializer, SupplierStabilitySerializer
from .tasks import catch_up, catch_up_in_background


def _check(fn: Callable[[], object]) -> str:
    try:
        fn()
        return "ok"
    except Exception as e:  # health endpoint: report, never raise
        return f"error: {e.__class__.__name__}"


def _redis() -> None:
    import redis
    from django.conf import settings

    redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_timeout=2).ping()


def _analytics() -> None:
    with connections[DB].cursor() as c:
        c.execute("SELECT 1")


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
@permission_classes([AllowAny])
def health(request: Request) -> Response:
    """Стан обох баз даних і черги."""
    res = {
        "postgres": _check(lambda: connection.cursor().execute("SELECT 1")),
        "analytics": _check(_analytics),
        "redis": _check(_redis),
    }
    return Response(res, status=200 if res["postgres"] == "ok" else 503)


# ---- reports from the analytics database (SQLite) ------------------------------------------------------------------


class AnalyticsUnavailable(APIException):
    status_code = 503
    default_detail = _l("Аналітична база недоступна. Решта програми працює, повторіть пізніше.")
    default_code = "analytics_unavailable"


def _date(value: str | None, default: date, name: str) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise ValidationError({name: _("Очікується дата РРРР-ММ-ДД.")}) from e


def _period(request: Request, default_days: int = 30) -> tuple[date, date]:
    d_to = _date(request.query_params.get("date_to"), timezone.localdate(), "date_to")
    d_from = _date(request.query_params.get("date_from"), d_to - timedelta(days=default_days - 1), "date_from")
    if d_from > d_to:
        raise ValidationError({"date_from": _("Початок періоду пізніше за кінець.")})
    if (d_to - d_from).days > 366 * 3:
        raise ValidationError({"date_from": _("Період не більше трьох років.")})
    return d_from, d_to


def _run[T](fn: Callable[..., T], *args: Any) -> T:
    try:
        return fn(*args)
    except ValidationError:
        raise
    except Exception as e:  # any failure of the analytics database → 503, OLTP keeps working
        raise AnalyticsUnavailable() from e


#: reports change only when the exporter brings new events (it bumps the cache version); the TTL is a safety net
REPORT_TTL = 60
CACHE_SPACE = "analytics"


def _report[T](fn: Callable[..., T], *args: Any) -> T:
    """Звіт аналітичної бази через кеш: ключ — назва звіту й параметри; помилка (503) не кешується.

    Спершу дотягує ненадіслані події (catch_up): так звіт актуальний і без Celery Beat."""
    if settings.ANALYTICS_BACKGROUND_CATCH_UP:
        catch_up_in_background()
    else:
        _run(catch_up)
    return cached(CACHE_SPACE, (fn.__name__, *args), REPORT_TTL, lambda: _run(fn, *args))


def _clean(rows: list[dict]) -> list[dict]:
    """Decimal → рядки, дати → ISO (точні значення для клієнта)."""
    return [{k: (v if isinstance(v, int | str | type(None)) else str(v)) for k, v in r.items()} for r in rows]


def _change_pct(first: Any, last: Any) -> str | None:
    """Зміна у відсотках (розрахунок — calc.change_pct), округлена для показу."""
    return q(change_pct(None if first is None else Decimal(first), None if last is None else Decimal(last)), 1)


PERIOD = [OpenApiParameter("date_from", str), OpenApiParameter("date_to", str)]


@extend_schema(parameters=PERIOD, responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
@renderer_classes(renderers(exports.CHANGES))
@permission_classes([perm_required("view.prices")])
def changes(request: Request) -> Response:
    """Найбільші зміни закупівельних цін і планової собівартості рецептур за період (за замовчуванням 30 днів)."""
    d_from, d_to = _period(request)
    rows = _report(reports.price_changes, d_from, d_to, 20)
    # a price is per purchase unit of the ingredient (docs/calc-rules.md §19): the unit goes next to it
    units = dict(Ingredient.all_objects.filter(pk__in=[r["ingredient_id"] for r in rows]).values_list("id", "unit"))
    prices = [
        {**r, "unit": units.get(r["ingredient_id"], ""), "change_pct": _change_pct(r["first_price"], r["last_price"])}
        for r in rows
    ]
    costs = [
        {**r, "change_pct": _change_pct(r["first_cost"], r["last_cost"])}
        for r in _report(reports.cost_changes, d_from, d_to, 20)
    ]
    return Response({"date_from": d_from, "date_to": d_to, "prices": _clean(prices), "costs": _clean(costs)})


def _id(request: Request, name: str) -> int:
    try:
        return int(request.query_params[name])
    except (KeyError, ValueError) as e:
        raise ValidationError({name: _("Очікується ціле число.")}) from e


@extend_schema(
    parameters=[OpenApiParameter("ingredient", int), OpenApiParameter("days", int)], responses=OpenApiTypes.OBJECT
)
@api_view(["GET"])
@renderer_classes(renderers(exports.PRICE_HISTORY))
@permission_classes([perm_required("view.prices")])
def price_history(request: Request) -> Response:
    """Закупівельна ціна сировини за днями (з надходжень і ручних цін)."""
    days = min(max(_id(request, "days") if "days" in request.query_params else 365, 1), 3650)
    return Response(
        _clean(_report(reports.price_history, _id(request, "ingredient"), timezone.localdate() - timedelta(days)))
    )


@extend_schema(
    parameters=[OpenApiParameter("recipe", int), OpenApiParameter("days", int)], responses=OpenApiTypes.OBJECT
)
@api_view(["GET"])
@renderer_classes(renderers(exports.COST_HISTORY))
@permission_classes([perm_required("view.prices")])
def cost_history(request: Request) -> Response:
    """Розрахункова собівартість 1 кг рецептури за днями (щоденні знімки)."""
    days = min(max(_id(request, "days") if "days" in request.query_params else 365, 1), 3650)
    return Response(
        _clean(_report(reports.cost_history, _id(request, "recipe"), timezone.localdate() - timedelta(days)))
    )


@extend_schema(parameters=[OpenApiParameter("recipe", int), *PERIOD], responses=CostExplainSerializer)
@api_view(["GET"])
@renderer_classes(renderers(exports.COST_EXPLAIN))
@permission_classes([perm_required("view.prices")])
def cost_explain(request: Request) -> Response:
    """Чому змінилася собівартість 1 кг рецептури за період: внесок цін сировини, залишок, нові версії."""
    d_from, d_to = _period(request)
    recipe = get_object_or_404(recipes_for(request_user(request)), pk=_id(request, "recipe"))
    return Response(CostExplainSerializer(explain.cost_explain(recipe, d_from, d_to)).data)


@extend_schema(parameters=PERIOD, responses=SupplierStabilitySerializer(many=True))
@api_view(["GET"])
@renderer_classes(renderers(exports.SUPPLIERS))
@permission_classes([perm_required("view.prices")])
def suppliers(request: Request) -> Response:
    """Надійність постачальників за період (за замовчуванням рік): стабільність цін, підвищення, середня зміна."""
    d_from, d_to = _period(request, 365)
    return Response(SupplierStabilitySerializer(_report(reports.supplier_stability, d_from, d_to), many=True).data)


@extend_schema(parameters=[OpenApiParameter("supplier", str), *PERIOD], responses=SupplierHistorySerializer(many=True))
@api_view(["GET"])
@renderer_classes(renderers(exports.SUPPLIER_HISTORY))
@permission_classes([perm_required("view.prices")])
def supplier_history(request: Request) -> Response:
    """Історія закупівель постачальника за період: ціни кожної сировини за датами і їх стабільність."""
    supplier = request.query_params.get("supplier", "").strip()
    if not supplier:
        raise ValidationError({"supplier": _("Оберіть постачальника.")})
    d_from, d_to = _period(request, 365)
    rows = _report(reports.supplier_history, supplier, d_from, d_to)
    units = dict(Ingredient.all_objects.filter(pk__in=[r["ingredient_id"] for r in rows]).values_list("id", "unit"))
    return Response(
        SupplierHistorySerializer([{**r, "unit": units.get(r["ingredient_id"], "")} for r in rows], many=True).data
    )
