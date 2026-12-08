"""API довідника сировини, категорій, синонімів, цін і статичних довідників."""

import dataclasses
from typing import Any

from django.db.models import OuterRef, QuerySet, Subquery
from django.http import HttpResponse
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.decorators import action, api_view
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer

from apps.core.audit import AuditedModelMixin
from apps.core.cache import cached
from apps.core.exceptions import DomainError
from apps.core.export import ExportMixin, is_file
from apps.core.rbac import ROLES
from apps.core.typing import request_user
from apps.recipes.calc import q

from . import exports, nutrition_xlsx, services
from .domain import ALLERGENS, ITEM_KINDS, UNITS
from .models import Category, Ingredient, Price
from .selectors import supplier_comparison, supplier_prices
from .serializers import (
    AnalogSerializer,
    CategorySerializer,
    IngredientSerializer,
    NutritionImportSerializer,
    NutritionStatsSerializer,
    PriceSerializer,
    PriceUnitResolveSerializer,
    SolidsImportSerializer,
    SupplierComparisonPageSerializer,
    SupplierImpactSerializer,
    SupplierPricesSerializer,
)


def _int(value: str | None, default: int) -> int:
    try:
        return int(value) if value else default
    except ValueError:
        return default


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class CategoryViewSet(AuditedModelMixin, viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    write_perm = "ingredient.edit"
    search_fields = ["name"]


def latest_price_subquery() -> Subquery:
    return Subquery(
        Price.objects.filter(ingredient=OuterRef("pk"), deleted_at__isnull=True, unit_check="")
        .order_by("-date", "-id")
        .values("price")[:1]
    )


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter("linked", bool),
            OpenApiParameter(
                "missing",
                str,
                enum=["price", "nutrition", "label_name", "allergens"],
                description="сировина без ціни / харчової цінності / назви для етикетки / перевірених алергенів",
            ),
        ]
    )
)
class IngredientViewSet(ExportMixin, AuditedModelMixin, viewsets.ModelViewSet):
    # latest price annotated in one query (no N+1 on the list)
    queryset = (
        Ingredient.objects.select_related("category")
        .prefetch_related("aliases")
        .annotate(latest_price=latest_price_subquery())
    )
    serializer_class = IngredientSerializer
    write_perm = "ingredient.edit"
    export_specs = {"list": exports.INGREDIENTS, "supplier_comparison": exports.SUPPLIER_COMPARISON}
    filterset_fields = ["kind", "category", "needs_review"]
    search_fields = ["name", "aliases__alias_key", "aliases__name", "code_1c"]
    ordering_fields = ["name", "updated_at"]

    action_perms = {
        "nutrition_template": "view",
        "nutrition_import": "ingredient.edit",
        "nutrition_stats": "view",
        "solids_from_workbook": "ingredient.edit",
        "suppliers": "view.prices",
        "supplier_impact": "view.prices",
        "supplier_comparison": "view.prices",
        "analogs": "view",
    }

    @extend_schema(responses=SupplierPricesSerializer(many=True))
    @action(detail=True, methods=["get"])
    def suppliers(self, request: Request, pk: str | None = None) -> Response:
        """Ціни закупівлі за рік по постачальниках (прибуткові накладні 1С): остання, мін./макс., зміна, історія."""
        rows = supplier_prices(self.get_object().pk)
        data = [{**dataclasses.asdict(r), "history": [{"date": d, "price": p} for d, p in r.history]} for r in rows]
        return Response(SupplierPricesSerializer(data, many=True).data)

    @extend_schema(responses=AnalogSerializer(many=True))
    @action(detail=True, methods=["get"])
    def analogs(self, request: Request, pk: str | None = None) -> Response:
        """Замінники сировини з 1С (регістр «Аналоги номенклатуры») із залишком кожного на складах."""
        rows = [
            {
                "analog": a.analog_id, "name": a.analog.name, "unit": a.analog.unit, "product_name": a.product_name,
                "qty": q(a.qty, 3), "analog_qty": q(a.analog_qty, 3), "priority": a.priority,
                "waste_pct": q(a.waste_pct, 2), "stock_qty": q(a.analog.stock_qty, 3),
            }
            for a in self.get_object().analogs.select_related("analog")
        ]  # fmt: skip
        return Response(AnalogSerializer(rows, many=True).data)

    @extend_schema(responses=SupplierImpactSerializer)
    @action(detail=True, methods=["get"], url_path="supplier-impact")
    def supplier_impact(self, request: Request, pk: str | None = None) -> Response:
        """Що буде із собівартістю виробів, якщо брати сировину в іншого постачальника: ₴ на 1 кг і за місяць."""
        from apps.recipes.selectors import supplier_impact

        item = self.get_object()
        today = timezone.localdate()
        pairs = [(r.supplier, r.last_price) for r in supplier_prices(item.pk, today) if r.count]
        return Response(SupplierImpactSerializer(supplier_impact(item, pairs, today)).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("search", str, description="частина назви сировини"),
            OpenApiParameter(
                "only",
                str,
                description="multi — ≥ 2 актуальних постачальники, rose — хтось підняв ціну, "
                "cheaper — є дешевший за ціну собівартості",
            ),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses=SupplierComparisonPageSerializer,
    )
    @action(detail=False, methods=["get"], url_path="supplier-comparison")
    def supplier_comparison(self, request: Request) -> Response:
        """Порівняння постачальників сировини: найдешевший, хто підняв ціну, економія за місяць (спершу найбільша)."""
        p = request.query_params
        rows = supplier_comparison(timezone.localdate())
        if search := p.get("search", "").strip().lower():
            rows = [r for r in rows if search in r["name"].lower()]
        only = p.get("only")
        if only == "multi":
            rows = [r for r in rows if r["fresh_count"] >= 2]
        elif only == "rose":
            rows = [r for r in rows if r["rose"]]
        elif only == "cheaper":
            rows = [r for r in rows if r["best_diff_pct"] is not None and r["best_diff_pct"] < 0]
        size = min(max(_int(p.get("page_size"), 50), 1), 200)
        page = max(_int(p.get("page"), 1), 1)
        if is_file(request):  # the file holds the whole selection
            size, page = len(rows) or 1, 1
        data = {"count": len(rows), "results": rows[(page - 1) * size : page * size]}
        return Response(SupplierComparisonPageSerializer(data).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("missing", bool, description="лише сировина без харчової цінності або СР"),
            OpenApiParameter("used", bool, description="лише сировина з рецептур, спершу найуживаніша"),
            OpenApiParameter("suggest", bool, description="підставити типові значення в порожні клітинки"),
        ],
        responses={(200, XLSX): OpenApiResponse(OpenApiTypes.BINARY)},
    )
    @action(detail=False, methods=["get"], url_path="nutrition-template")
    def nutrition_template(self, request: Request) -> HttpResponse:
        """Шаблон xlsx для масового заповнення харчової цінності, сухих речовин, складу й алергенів сировини."""
        p = request.query_params
        qs = Ingredient.objects.filter(kind="RAW")
        if p.get("missing") in ("1", "true"):
            qs = qs.filter(nutrition_xlsx.missing_q())
        used = nutrition_xlsx.usage() if p.get("used") in ("1", "true") else None
        data = nutrition_xlsx.export(qs, used=used, suggest=p.get("suggest") in ("1", "true"))
        resp = HttpResponse(data, content_type=XLSX)
        resp["Content-Disposition"] = f'attachment; filename="kbzhv-syrovyna-{timezone.localdate():%Y%m%d}.xlsx"'
        return resp

    @extend_schema(
        parameters=[OpenApiParameter("dry_run", bool)],
        request={
            "multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}
        },
        responses=NutritionImportSerializer,
    )
    @action(detail=False, methods=["post"], url_path="nutrition-import", parser_classes=[MultiPartParser])
    def nutrition_import(self, request: Request) -> Response:
        """Завантаження заповненого шаблону: змінюються лише заповнені клітинки; `dry_run=1` — лише перевірка."""
        f = request.FILES.get("file")
        if f is None:
            raise DomainError(_("Оберіть заповнений файл xlsx."), "file")
        dry_run = request.query_params.get("dry_run") in ("1", "true")
        res = nutrition_xlsx.import_(f.read(nutrition_xlsx.MAX_BYTES + 1), request_user(request), dry_run=dry_run)
        return Response(NutritionImportSerializer({**dataclasses.asdict(res), "dry_run": dry_run}).data)

    @extend_schema(responses=NutritionStatsSerializer)
    @action(detail=False, methods=["get"], url_path="nutrition-stats")
    def nutrition_stats(self, request: Request) -> Response:
        """Звірка харчової цінності й СР: скільки сировини з рецептур не заповнено, для скількох є типові дані."""
        return Response(NutritionStatsSerializer(nutrition_xlsx.stats()).data)

    @extend_schema(
        parameters=[OpenApiParameter("dry_run", bool)],
        request={
            "multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}
        },
        responses=SolidsImportSerializer,
    )
    @action(detail=False, methods=["post"], url_path="solids-from-workbook", parser_classes=[MultiPartParser])
    def solids_from_workbook(self, request: Request) -> Response:
        """СР, жир і цукор сировини з розрахункових листів файлу технолога (xlsx) у порожні поля карток."""
        from apps.integration_1c.services import XLSX_MAX_BYTES, import_solids

        f = request.FILES.get("file")
        if f is None:
            raise DomainError(_("Оберіть файл xlsx."), "file")
        dry_run = request.query_params.get("dry_run") in ("1", "true")
        res = import_solids(f.read(XLSX_MAX_BYTES + 1), request_user(request), dry_run=dry_run)
        return Response(SolidsImportSerializer({**dataclasses.asdict(res), "dry_run": dry_run}).data)

    def get_queryset(self) -> QuerySet[Ingredient]:
        """`?linked=1` — лише записи з 1С, `?linked=0` — лише без GUID 1С (для зіставлення).

        `?missing=price` / `?missing=nutrition` — сировина без жодної ціни / без харчової цінності (ті самі умови, що
        в лічильниках робочого столу, щоб плитка «Сировина без ціни» відкривала саме ці рядки);
        `?missing=label_name` / `?missing=allergens` — без назви для етикетки / з неперевіреними алергенами."""
        qs = super().get_queryset()
        p = self.request.query_params
        linked = p.get("linked")
        if linked in ("1", "true"):
            qs = qs.exclude(external_id="")
        elif linked in ("0", "false"):
            qs = qs.filter(external_id="")
        missing = p.get("missing")
        if missing == "price":
            qs = qs.filter(kind="RAW", prices__isnull=True)
        elif missing == "nutrition":
            qs = qs.filter(kind="RAW", protein__isnull=True)
        elif missing == "label_name":
            qs = qs.filter(kind="RAW", label_name="")
        elif missing == "allergens":
            qs = qs.filter(kind="RAW", allergens_verified=False)
        return qs


TO_REVIEW = OpenApiParameter("to_review", bool, description="лише ціни з неперевіреною одиницею")


@extend_schema_view(list=extend_schema(parameters=[TO_REVIEW]))
class PriceViewSet(ExportMixin, AuditedModelMixin, viewsets.ModelViewSet):
    queryset = Price.objects.select_related("ingredient")
    serializer_class = PriceSerializer
    read_perm = "view.prices"
    write_perm = "price.edit"
    export_specs = {"list": exports.PRICES}
    filterset_fields = ["ingredient", "supplier", "source", "unit_check"]
    ordering_fields = ["date"]

    def get_queryset(self) -> QuerySet[Price]:
        qs = super().get_queryset()
        if self.request.query_params.get("to_review") in ("1", "true"):
            qs = qs.exclude(unit_check="")
        return qs

    @extend_schema(request=PriceUnitResolveSerializer, responses=PriceSerializer)
    @action(detail=True, methods=["post"], url_path="resolve-unit")
    def resolve_unit(self, request: Request, pk: str | None = None) -> Response:
        """Технолог перевірив одиницю ціни (docs/calc-rules.md §19): `pack_qty` — ціна за упаковку з N одиниць
        закупівлі, ціна стане `ціна в джерелі / N`; без `pack_qty` — ціна правильна.
        Ціна повертається в собівартість."""
        ser = PriceUnitResolveSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        pack_qty = ser.validated_data.get("pack_qty")
        price = services.resolve_unit(self.get_object().pk, request_user(request), pack_qty=pack_qty)
        return Response(PriceSerializer(price).data)

    def perform_create(self, serializer: BaseSerializer[Any]) -> None:
        serializer.validated_data["created_by"] = request_user(self.request)
        super().perform_create(serializer)


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
def dictionaries(request: Request) -> Response:
    """Статичні довідники для UI (кешуються окремо для кожної мови)."""

    def build() -> dict[str, dict[str, str]]:
        # lazy translations are resolved here, so the cached value is plain text in the request language
        return {
            name: {k: str(v) for k, v in items.items()}
            for name, items in (
                ("allergens", ALLERGENS),
                ("units", UNITS),
                ("item_kinds", ITEM_KINDS),
                ("roles", ROLES),
            )
        }

    return Response(cached("dictionaries", (get_language(),), 60 * 60, build))
