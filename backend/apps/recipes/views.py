"""API рецептур: CRUD, версії, собівартість, масштабування, потреба в сировині."""

from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any, overload

from django.conf import settings
from django.db.models import QuerySet
from django.http import HttpResponse
from django.utils import timezone, translation
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer

from apps.catalog.models import Ingredient
from apps.core.audit import AuditedModelMixin
from apps.core.export import ExportMixin, file_response, fmt_param
from apps.core.typing import request_body, request_user

from . import doc_export, exports, instructions, labels, pdf, services, techcard
from .calc import (
    THOUSAND,
    Pricing,
    RecipeCalc,
    calc_recipe,
    expand_to_ingredients,
    ingredient_stock_qty,
    margin,
    margin_risk,
    net_of_vat,
    pricing,
    q,
    round_up_qty,
    scale_lines,
    solids_summary,
    tech_matrix,
    to_basis,
)
from .calc import signoff_card as build_signoff_card
from .models import Recipe, RecipeLine, RecipeVersion, SalePrice, TechCard, TrialBake
from .selectors import (
    DbResolver,
    calc_for,
    draft_review,
    issue_base,
    issue_text,
    latest_sale_prices,
    margin_risk_rows,
    onec_production,
    output_stats,
    recipes_for,
    versions_for,
)
from .serializers import (
    ApproveDraftsResultSerializer,
    ApproveDraftsSerializer,
    CostingRowSerializer,
    DraftRowSerializer,
    DraftSummarySerializer,
    InstructionSaveSerializer,
    InstructionSerializer,
    LabelCheckSerializer,
    LabelSerializer,
    LineRecipeSerializer,
    MarginRiskRowSerializer,
    OnecProductionSerializer,
    OutputSerializer,
    RecipeSerializer,
    RecipeVersionSerializer,
    SalePriceTypeSerializer,
    TechCardDataSerializer,
    TechCardSaveSerializer,
    TrialBakeSerializer,
)

ZERO = Decimal(0)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
#: документ рецептури: PDF для друку або (`?file=xlsx`) Excel з тими самими таблицями
FILE_PARAM = OpenApiParameter("file", str, enum=["pdf", "xlsx"], description="pdf (за замовчуванням) або xlsx")
DOC_FILES = {
    (200, "application/pdf"): OpenApiResponse(OpenApiTypes.BINARY),
    (200, XLSX): OpenApiResponse(OpenApiTypes.BINARY),
}


@overload
def positive_decimal(value: Any, name: str, default: Decimal) -> Decimal: ...
@overload
def positive_decimal(value: Any, name: str, default: None = None) -> Decimal | None: ...
def positive_decimal(value: Any, name: str, default: Decimal | None = None) -> Decimal | None:
    """Додатне число з параметра запиту (приймається "1,5"); порожнє → значення за замовчуванням."""
    if value in (None, ""):
        return default
    try:
        d = Decimal(str(value).replace(",", "."))
    except InvalidOperation as e:
        raise serializers.ValidationError({name: _("Очікується число.")}) from e
    if not d.is_finite() or d <= 0:
        raise serializers.ValidationError({name: _("Має бути більшим за нуль.")})
    return d


def solids_payload(c: RecipeCalc) -> dict[str, str | None] | None:
    """Сухі речовини, вологість, жир і цукор на СР (на 100 г виробу); None — не в усієї сировини є СР."""
    if not c.solids_complete:
        return None
    s = solids_summary(c.solids100)
    return {
        "dry_pct": q(s.dry_pct, 2),
        "moisture_pct": q(s.moisture_pct, 2),
        "fat_pct": q(s.fat_pct, 2),
        "sugar_pct": q(s.sugar_pct, 2),
        "fat_on_dry_pct": q(s.fat_on_dry_pct, 2),
        "sugar_on_dry_pct": q(s.sugar_on_dry_pct, 2),
    }


def _pricing(recipe: Recipe, c: RecipeCalc) -> Pricing:
    return pricing(
        c,
        overhead_pct=recipe.overhead_pct or ZERO,
        markup_pct=recipe.markup_pct or ZERO,
        piece_mass_g=recipe.piece_mass_g,
        pcs_per_batch=recipe.pcs_per_batch,
        actual_price=recipe.actual_price,
        price_unit=recipe.actual_price_unit,
    )


def sale_prices_payload(recipe: Recipe, p: Pricing, prices: dict[str, SalePrice]) -> list[dict[str, Any]]:
    """Ціни продажу з 1С за типами: ціна як у 1С, в одиниці розрахунку й маржа кожного типу (calc §28)."""
    rows = []
    for t in sorted(prices):
        sp = prices[t]
        net = net_of_vat(sp.price, sp.vat_included, Decimal(settings.ONEC_VAT_PCT))
        basis_price = to_basis(net, sp.unit, p.basis, recipe.piece_mass_g, per_unit=True)
        m, m_pct = margin(p.full_cost, basis_price)
        rows.append(
            {
                "price_type": t,
                "date": sp.date,
                "price": q(sp.price, 2),
                "unit": sp.unit,
                "vat_included": sp.vat_included,
                "basis_price": q(basis_price, 2),
                "margin_amount": q(m, 2),
                "margin_pct": q(m_pct, 2),
                "main": t == recipe.actual_price_type,
            }
        )
    return rows


def cost_payload(recipe: Recipe, c: RecipeCalc, show_prices: bool) -> dict[str, Any]:
    def money(x: Decimal | None) -> str | None:
        return q(x, 2) if show_prices else None

    p = _pricing(recipe, c)
    return {
        "recipe": recipe.id,
        "name": c.name,
        "complete": c.complete,
        "approximate": c.approximate,
        "sum_net_g": q(c.sum_net_g, 1),
        "yield_g": q(c.yield_g, 1),
        "cooking_loss_pct": q(c.cooking_loss_pct, 2),
        "material_cost": money(c.material_cost),
        "packaging_cost": money(c.packaging_cost),
        "cost_per_kg": money(c.cost_per_kg),
        "pricing": {
            "basis": p.basis,
            "material": money(p.material),
            "overhead": money(p.overhead),
            "packaging": money(p.packaging),
            "full_cost": money(p.full_cost),
            "recommended_price": money(p.recommended_price),
            "actual_price": money(p.actual_price),
            "margin_amount": money(p.margin_amount),
            "margin_pct": q(p.margin_pct, 2) if show_prices else None,
            "price_type": recipe.actual_price_type if show_prices else None,
            "price_date": recipe.actual_price_date if show_prices else None,
        },
        "sale_prices": (
            sale_prices_payload(recipe, p, latest_sale_prices([recipe.pk]).get(recipe.pk, {})) if show_prices else []
        ),
        "nutrition100": {k: q(v, 0 if k in ("kcal", "kj") else 2) for k, v in c.nutrition100.items()},
        "nutrition_complete": c.nutrition_complete,
        "solids": solids_payload(c),
        "allergens": c.allergens,
        "may_contain": c.may_contain,
        # raw materials whose allergens nobody confirmed: an empty `allergens` then means «unknown», not «none»
        "allergens_unverified": c.allergens_unverified,
        "issues": [{"code": i, "text": issue_text(i)} for i in c.issues],
        "lines": [
            {
                "index": ln.index,
                "type": ln.type,
                "name": ln.name,
                "ref_id": ln.ref_id,
                "qty": q(ln.qty, 3),
                "unit": ln.unit,
                "gross_g": q(ln.gross_g, 1),
                "net_g": q(ln.net_g, 1),
                "waste_pct": q(ln.waste_pct, 2),
                "cost": money(ln.cost),
                "price": q(ln.price, 2) if show_prices else None,  # per purchase unit `price_unit` (§19)
                "price_unit": ln.price_unit,
                "share": q(ln.share, 2) if show_prices else None,
                "issues": [issue_text(i) for i in ln.issues],
            }
            for ln in c.lines
        ],
    }


class RecipeViewSet(ExportMixin, AuditedModelMixin, viewsets.ModelViewSet):
    queryset = Recipe.objects.all()
    serializer_class = RecipeSerializer
    write_perm = "recipe.edit"
    action_perms = {
        "costing_card": "view.prices",
        "signoff_card": "view.prices",
        "costing": "view.prices",
        "margin_risk": "view.prices",
        "sale_price_types": "view.prices",
        "label_check": "view",
        "label_check_1c": "view",
        "output": "view",
        "onec_production": "view",
        "instruction": "view",  # PUT is checked inside: recipe.edit
        "tech_card_data": "view",  # PUT is checked inside: recipe.edit
    }
    export_specs = {
        "list": exports.RECIPES,
        "costing": exports.COSTING,
        "output": exports.OUTPUT,
        "margin_risk": exports.MARGIN_RISK,
    }
    filterset_fields = ["kind", "scope", "status", "category"]
    search_fields = ["name", "code", "aliases__name"]
    ordering_fields = ["name", "updated_at"]

    def get_queryset(self) -> QuerySet[Recipe]:
        if getattr(self, "swagger_fake_view", False):
            return Recipe.objects.none()
        return recipes_for(request_user(self.request))

    def perform_create(self, serializer: BaseSerializer[Any]) -> None:
        serializer.validated_data["created_by"] = request_user(self.request)
        super().perform_create(serializer)

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        services.delete_recipe(self.get_object(), request_user(request))
        return Response(status=204)

    @extend_schema(
        parameters=[OpenApiParameter("version", int), OpenApiParameter("date", str, description="YYYY-MM-DD")]
    )
    @action(detail=True, methods=["get"])
    def cost(self, request: Request, pk: str | None = None) -> Response:
        """Собівартість, ціноутворення, харчова цінність і алергени поточної (або вказаної) версії."""
        recipe = self.get_object()
        version = None
        if request.query_params.get("version"):
            version = recipe.versions.filter(pk=request.query_params["version"]).first()
            if version is None:
                raise serializers.ValidationError({"version": _("Версію не знайдено.")})
        on_date = parse_date(request.query_params.get("date") or "") or None
        c, _unused = calc_for(recipe, version, on_date)
        return Response(cost_payload(recipe, c, request_user(request).has_role_perm("view.prices")))

    @extend_schema(
        parameters=[OpenApiParameter("k", str), OpenApiParameter("target_g", str), OpenApiParameter("pcs", str)]
    )
    @action(detail=True, methods=["get"])
    def scale(self, request: Request, pk: str | None = None) -> Response:
        """Масштабування за коефіцієнтом, цільовою масою або кількістю штук (сама рецептура не змінюється)."""
        recipe = self.get_object()
        c, _unused = calc_for(recipe)
        params = request.query_params
        # k wins; target_g and pcs are read (and validated) only when they are actually used
        k = positive_decimal(params.get("k"), "k")
        if k is None and c.yield_g > 0:
            target_g = positive_decimal(params.get("target_g"), "target_g")
            k = target_g / c.yield_g if target_g is not None else None
        if k is None and recipe.pcs_per_batch:
            pcs = positive_decimal(params.get("pcs"), "pcs")
            k = pcs / recipe.pcs_per_batch if pcs is not None else None
        k = k or Decimal(1)
        show = request_user(request).has_role_perm("view.prices")
        return Response(
            {
                "k": q(k, 4),
                "yield_g": q(c.yield_g * k, 1),
                "lines": [
                    {
                        **ln,
                        "qty": q(ln["qty"], 3),
                        "gross_g": q(ln["gross_g"], 1),
                        "net_g": q(ln["net_g"], 1),
                        "cost": q(ln["cost"], 2) if show else None,
                    }
                    for ln in scale_lines(c, k)
                ],
            }
        )

    @extend_schema(parameters=[OpenApiParameter("batches", str)])
    @action(detail=True, methods=["get"])
    def requirements(self, request: Request, pk: str | None = None) -> Response:
        """Потреба в сировині на N замісів (НФ розкладено до сировини)."""
        recipe = self.get_object()
        k = positive_decimal(request.query_params.get("batches"), "batches", Decimal(1))
        need = expand_to_ingredients(recipe.id, DbResolver(include_lab=recipe.scope == "LAB"), k)
        ings = Ingredient.all_objects.in_bulk(list(need))

        def row(i: int, v: dict[str, Decimal]) -> dict[str, Any]:
            ing = ings.get(i)
            stock_qty = ingredient_stock_qty(v["gross_g"], v["pcs"], ing.grams_per_unit()) if ing else None
            return {
                "ingredient": i,
                "name": ing.name if ing else None,
                "gross_kg": q(v["gross_g"] / THOUSAND, 3),
                "pcs": q(v["pcs"], 3),
                # in the stock (purchase) unit: what the storekeeper issues, e.g. eggs in pieces
                "qty": None if stock_qty is None else round_up_qty(stock_qty),
                "unit": ing.unit if ing else None,
            }

        rows = [row(i, v) for i, v in need.items()]
        return Response(sorted(rows, key=lambda r: r["name"] or ""))

    @extend_schema(
        parameters=[OpenApiParameter("search", str), OpenApiParameter("kind", str), OpenApiParameter("page", int)],
        responses=CostingRowSerializer(many=True),
    )
    @action(detail=False, methods=["get"])
    def costing(self, request: Request) -> Response:
        """Реєстр калькуляцій: собівартість і ціна виробів сторінки одним знімком (спільний кеш розрахунку НФ)."""
        qs = self.filter_queryset(self.get_queryset()).filter(scope="PRODUCTION")
        page = self.paginate_queryset(qs) or []
        return self.get_paginated_response(CostingRowSerializer(self._costing_rows(page), many=True).data)

    @staticmethod
    def _costing_rows(recipes: list[Recipe]) -> list[dict[str, Any]]:
        """Рядки реєстру: один DbResolver і спільний кеш НФ на всі рецептури (без N+1)."""
        r = DbResolver()
        r.preload(rec.id for rec in recipes)
        memo: dict[int, RecipeCalc] = {}
        rows = []
        for rec in recipes:
            c = calc_recipe(rec.id, r, memo)
            p = _pricing(rec, c)
            v = rec.current_version()
            rows.append(
                {
                    "id": rec.id,
                    "name": rec.name,
                    "kind": rec.kind,
                    "version": v.no if v else None,
                    "version_status": v.status if v else None,
                    "complete": c.complete,
                    "issues": len(c.issues),
                    "cost_per_kg": q(c.cost_per_kg, 2),
                    "basis": p.basis,
                    "full_cost": q(p.full_cost, 2),
                    "actual_price": q(p.actual_price, 2),
                    "price_type": rec.actual_price_type,
                    "margin_pct": q(p.margin_pct, 2),
                    "breakeven_pct": q(margin_risk(p, Decimal(0)).breakeven_pct, 1),
                }
            )
        return rows

    @extend_schema(responses=SalePriceTypeSerializer(many=True))
    @action(detail=False, methods=["get"], url_path="sale-price-types")
    def sale_price_types(self, request: Request) -> Response:
        """Типи цін продажу з 1С: скільки виробів має кожен і який основний (calc §28)."""
        counts = Counter(
            SalePrice.objects.values_list("price_type", "recipe_id").distinct().values_list("price_type", flat=True)
        )
        main = Counter(
            Recipe.objects.filter(scope="PRODUCTION")
            .exclude(actual_price_type="")
            .values_list("actual_price_type", flat=True)
        )
        types = sorted(counts, key=lambda t: (-main.get(t, 0), -counts[t], t))
        rows = [{"price_type": t, "products": counts[t], "main_for": main.get(t, 0)} for t in types]
        return Response(SalePriceTypeSerializer(rows, many=True).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("raise_pct", str, description="на скільки % подорожчає сировина (типово 10)"),
            OpenApiParameter("pack", bool, description="подорожчає й пакування"),
            OpenApiParameter("price_type", str, description="тип ціни продажу з 1С; порожньо — основна ціна"),
            OpenApiParameter("level", str, description="LOSS | RISK | OK — лише вироби з таким станом"),
            OpenApiParameter("search", str),
        ],
        responses=MarginRiskRowSerializer(many=True),
    )
    @action(detail=False, methods=["get"], url_path="margin-risk")
    def margin_risk(self, request: Request) -> Response:
        """Маржа виробів і що з нею буде при подорожчанні сировини на N %: хто стане збитковим, запас кожного,
        маржа й подорожчання за місяць з випуском з 1С (calc §29). Лише чинні вироби виробництва з ціною продажу."""
        params = request.query_params
        raise_pct = positive_decimal(params.get("raise_pct"), "raise_pct", Decimal(10))
        level = (params.get("level") or "").strip().upper()
        search = (params.get("search") or "").strip().lower()
        rows = margin_risk_rows(
            raise_pct, params.get("pack") in ("1", "true", "True"), (params.get("price_type") or "").strip()
        )
        rows = [r for r in rows if (not level or r["level"] == level) and search in str(r["name"]).lower()]
        return Response(MarginRiskRowSerializer(rows, many=True).data)

    @extend_schema(responses=LabelSerializer)
    @action(detail=True, methods=["get"])
    def label(self, request: Request, pk: str | None = None) -> Response:
        """Етикетка: склад за спаданням маси, алергени, харчова цінність, маса, штрихкод, готовий текст."""
        recipe = self.get_object()
        with translation.override(settings.LANGUAGE_CODE):
            data = labels.build(recipe)
        return Response(LabelSerializer(data).data)

    @extend_schema(
        request={
            "multipart/form-data": {"type": "object", "properties": {"file": {"type": "string", "format": "binary"}}}
        },
        responses=LabelCheckSerializer(many=True),
    )
    @action(detail=False, methods=["post"], url_path="label-check")
    def label_check(self, request: Request) -> Response:
        """Перевірка файлу зі штрихкодами (xlsx/csv): штрихкод, назва, маса, склад і алергени проти рецептур."""
        f = request.FILES.get("file")
        if f is None:
            raise serializers.ValidationError({"file": _("Оберіть файл зі штрихкодами (xlsx або csv).")})
        rows = labels.check(f.read(labels.MAX_BYTES + 1), f.name or "")
        return Response(LabelCheckSerializer(rows, many=True).data)

    @extend_schema(responses=OutputSerializer)
    @action(detail=True, methods=["get"])
    def output(self, request: Request, pk: str | None = None) -> Response:
        """Випуск виробу з 1С: середній за останні місяці й помісячно за рік."""
        recipe = self.get_object()
        stat = output_stats([recipe.pk]).get(recipe.pk)
        months = list(recipe.monthly_output.all()[:12])
        return Response(
            OutputSerializer(
                {
                    "avg_month": stat.qty if stat else None,
                    "avg_kg": stat.kg if stat else None,
                    "unit": stat.unit if stat else (months[0].unit if months else ""),
                    "months": [{"month": m.month, "qty": m.qty, "unit": m.unit, "kg": m.kg} for m in months],
                }
            ).data
        )

    @extend_schema(responses=OnecProductionSerializer)
    @action(detail=True, methods=["get"], url_path="onec-production")
    def onec_production(self, request: Request, pk: str | None = None) -> Response:
        """Виробництво виробу за даними 1С: норма й факт витрат складників за місяцями, брак з причинами,
        собівартість 1С поруч із плановою (суми — лише ролям з `view.prices`)."""
        recipe = self.get_object()
        p = None
        if request_user(request).has_role_perm("view.prices"):
            c, _unused = calc_for(recipe)
            p = _pricing(recipe, c)
        return Response(OnecProductionSerializer(onec_production(recipe, p)).data)

    @extend_schema(responses=LabelCheckSerializer(many=True))
    @action(detail=False, methods=["get"], url_path="label-check-1c")
    def label_check_1c(self, request: Request) -> Response:
        """Перевірка етикеток за даними 1С без файлу: штрихкод, вага й термін придатності виробів у виробництві."""
        return Response(LabelCheckSerializer(labels.check_onec(), many=True).data)

    def _target_g(self, recipe: Recipe, request: Request) -> Decimal:
        """Маса заміса з `target_kg` або `pcs` (× маса 1 шт); за замовчуванням — вихід партії."""
        p = request.query_params
        kg = positive_decimal(p.get("target_kg"), "target_kg")
        if kg is not None:
            return kg * THOUSAND
        pcs = positive_decimal(p.get("pcs"), "pcs")
        if pcs is not None:
            if not recipe.piece_mass_g:
                raise serializers.ValidationError({"pcs": _("У рецептури не задано масу 1 шт.")})
            return pcs * recipe.piece_mass_g
        v = recipe.current_version()
        return v.yield_g if v else THOUSAND

    @extend_schema(
        parameters=[OpenApiParameter("target_kg", str), OpenApiParameter("pcs", str)],
        responses=LineRecipeSerializer,
    )
    @action(detail=True, methods=["get"], url_path="line-recipe")
    def line_recipe(self, request: Request, pk: str | None = None) -> Response:
        """Робоча рецептура для лінії на заміс (кг або шт): виріб і кожен НФ окремо, без цін."""
        recipe = self.get_object()
        target = self._target_g(recipe, request)
        data = {"target_kg": q(target / THOUSAND, 3), "sections": instructions.line_recipe(recipe, target)}
        return Response(LineRecipeSerializer(data).data)

    @extend_schema(
        parameters=[OpenApiParameter("target_kg", str), OpenApiParameter("pcs", str), FILE_PARAM],
        responses=DOC_FILES,
    )
    @action(detail=True, methods=["get"], url_path="line-recipe-pdf")
    def line_recipe_pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        """Робоча рецептура PDF для друку на лінію."""
        recipe = self.get_object()
        target = self._target_g(recipe, request)
        fmt = fmt_param(request)
        with translation.override(settings.LANGUAGE_CODE):
            h = self._header(recipe, "РОБОЧА РЕЦЕПТУРА")
            target_kg = q(target / THOUSAND, 3) or ""
            sections = instructions.line_recipe(recipe, target)
            if fmt == "xlsx":
                return file_response(
                    doc_export.line_recipe(h, target_kg, sections, f"robocha-retseptura-{recipe.pk}"), fmt
                )
            body = pdf.line_recipe(h, target_kg, sections)
        return self._file(body, f"robocha-retseptura-{recipe.pk}.pdf")

    @extend_schema(methods=["GET"], responses=InstructionSerializer)
    @extend_schema(methods=["PUT"], request=InstructionSaveSerializer, responses=InstructionSerializer)
    @action(detail=True, methods=["get", "put"])
    def instruction(self, request: Request, pk: str | None = None) -> Response:
        """Технологічна інструкція: розділи (порожні заповнюються з рецептури). PUT — право recipe.edit."""
        recipe = self.get_object()
        if request.method == "PUT":
            if not request_user(request).has_role_perm("recipe.edit"):
                raise PermissionDenied()
            s = InstructionSaveSerializer(data=request.data)
            s.is_valid(raise_exception=True)
            instructions.save_instruction(
                recipe, s.validated_data.get("number", ""), s.validated_data["sections"], request_user(request)
            )
        with translation.override(settings.LANGUAGE_CODE):
            return Response(InstructionSerializer(instructions.instruction(recipe)).data)

    @extend_schema(methods=["GET"], responses=TechCardDataSerializer)
    @extend_schema(methods=["PUT"], request=TechCardSaveSerializer, responses=TechCardDataSerializer)
    @action(detail=True, methods=["get", "put"], url_path="tech-card-data")
    def tech_card_data(self, request: Request, pk: str | None = None) -> Response:
        """Дані технологічної карти (№ рецептури, органолептика, норми, мікробіологія...). PUT — право recipe.edit."""
        recipe = self.get_object()
        if request.method == "PUT":
            if not request_user(request).has_role_perm("recipe.edit"):
                raise PermissionDenied()
            s = TechCardSaveSerializer(data=request.data)
            s.is_valid(raise_exception=True)
            techcard.save(recipe, s.validated_data, request_user(request))
        with translation.override(settings.LANGUAGE_CODE):
            return Response(TechCardDataSerializer(techcard.data(recipe)).data)

    @extend_schema(parameters=[FILE_PARAM], responses=DOC_FILES)
    @action(detail=True, methods=["get"], url_path="instruction-pdf")
    def instruction_pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        """Технологічна інструкція PDF."""
        recipe = self.get_object()
        with translation.override(settings.LANGUAGE_CODE):
            data = instructions.instruction(recipe)
            _c, r = calc_for(recipe)
            m = tech_matrix(recipe.id, r)
            h = self._header(recipe, "ТЕХНОЛОГІЧНА ІНСТРУКЦІЯ")
            if fmt_param(request) == "xlsx":
                report = doc_export.instruction(h, data["number"], data["sections"], m, f"ti-{recipe.pk}")
                return file_response(report, "xlsx")
            body = pdf.instruction(h, data["number"], data["sections"], m)
        return self._file(body, f"ti-{recipe.pk}.pdf")

    def _header(self, recipe: Recipe, title: str) -> pdf.Header:
        v = recipe.current_version()
        return pdf.Header(
            title=title, recipe=recipe.name, code=recipe.code,
            version=f"v{v.no} ({v.get_status_display()})" if v else "—",
            yield_g=v.yield_g if v else Decimal(0), piece_mass_g=recipe.piece_mass_g, on_date=timezone.localdate(),
        )  # fmt: skip

    @staticmethod
    def _file(body: bytes, name: str) -> HttpResponse:
        resp = HttpResponse(body, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
        return resp

    def _version(self, recipe: Recipe, request: Request) -> RecipeVersion | None:
        raw = request.query_params.get("version")
        if not raw:
            return recipe.current_version()
        version = recipe.versions.filter(pk=raw).first()
        if version is None:
            raise serializers.ValidationError({"version": _("Версію не знайдено.")})
        return version

    def _pdf(self, recipe: Recipe, version: RecipeVersion | None, kind: str, fmt: str = "pdf") -> HttpResponse:
        c, r = calc_for(recipe, version)
        issues = [issue_text(i) for i in c.issues]
        today = timezone.localdate()
        h = pdf.Header(
            title="КАЛЬКУЛЯЦІЙНА КАРТА" if kind == "costing" else "ТЕХНОЛОГІЧНА КАРТА",
            recipe=recipe.name,
            code=recipe.code,
            version=(f"v{version.no} ({version.get_status_display()})" if version else "—"),
            yield_g=c.yield_g,
            piece_mass_g=recipe.piece_mass_g,
            on_date=today,
        )
        base = f"{'kalkuliatsiia' if kind == 'costing' else 'tekhkarta'}-{recipe.pk}"
        if kind == "costing":
            if fmt == "xlsx":
                return file_response(doc_export.costing_card(h, c, _pricing(recipe, c), issues, base), fmt)
            body = pdf.costing_card(h, c, _pricing(recipe, c), issues)
        else:
            d = techcard.data(recipe, version)
            m = tech_matrix(recipe.id, r)
            packs = [(ln.name, f"{format(ln.qty.normalize(), 'f').replace('.', ',')} шт") for ln in c.lines
                     if ln.type == "PACK"]  # fmt: skip
            args = (h, d, m, c, packs, recipe.storage, recipe.shelf_life_hours, issues)
            if fmt == "xlsx":
                return file_response(doc_export.tech_card(*args, base), fmt)
            body = pdf.tech_card(*args)
        name = f"{base}-{today:%Y%m%d}.pdf"
        resp = HttpResponse(body, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
        return resp

    @extend_schema(
        parameters=[OpenApiParameter("version", int), FILE_PARAM],
        responses=DOC_FILES,
    )
    @action(detail=True, methods=["get"], url_path="costing-card")
    def costing_card(self, request: Request, pk: str | None = None) -> HttpResponse:
        """Калькуляційна карта PDF (з цінами: право view.prices). Документ — завжди українською."""
        recipe = self.get_object()
        with translation.override(settings.LANGUAGE_CODE):
            return self._pdf(recipe, self._version(recipe, request), "costing", fmt_param(request))

    @extend_schema(
        parameters=[OpenApiParameter("version", int), FILE_PARAM],
        responses=DOC_FILES,
    )
    @action(detail=True, methods=["get"], url_path="signoff-card")
    def signoff_card(self, request: Request, pk: str | None = None) -> HttpResponse:
        """Калькуляція «на підпис» PDF за зразком технолога: склад на 1 шт з цінами, розшифровка НФ, «Узгоджено»
        (право view.prices). Документ — завжди українською."""
        recipe = self.get_object()
        version = self._version(recipe, request)
        fmt = fmt_param(request)
        with translation.override(settings.LANGUAGE_CODE):
            c, r = calc_for(recipe, version)
            card = build_signoff_card(
                recipe.id, r, piece_mass_g=recipe.piece_mass_g, pcs_per_batch=recipe.pcs_per_batch
            )
            saved = TechCard.objects.filter(recipe=recipe).first()
            sku = pdf.Sku(
                number=(saved.number if saved else "") or recipe.code, ean=recipe.ean, label=recipe.variant_label
            )
            issues = [issue_text(i) for i in c.issues]
            if fmt == "xlsx":
                ean = " ".join(x for x in (sku.ean, f"«{sku.label}»" if sku.label else "") if x)
                name = f"kalkuliatsiia-na-pidpys-{recipe.pk}"
                return file_response(doc_export.signoff_card(recipe.name, sku.number, ean, card, issues, name), fmt)
            body = pdf.signoff_card(recipe.name, sku, card, issues, timezone.localdate())
        return self._file(body, f"kalkuliatsiia-na-pidpys-{recipe.pk}.pdf")

    @extend_schema(
        parameters=[OpenApiParameter("version", int), FILE_PARAM],
        responses=DOC_FILES,
    )
    @action(detail=True, methods=["get"], url_path="tech-card")
    def tech_card(self, request: Request, pk: str | None = None) -> HttpResponse:
        """Технологічна карта PDF без цін (доступна й майстру виробництва). Документ — завжди українською."""
        recipe = self.get_object()
        with translation.override(settings.LANGUAGE_CODE):
            return self._pdf(recipe, self._version(recipe, request), "tech", fmt_param(request))

    @action(detail=True, methods=["get"], url_path="used-in")
    def used_in(self, request: Request, pk: str | None = None) -> Response:
        """Рецептури, версії яких містять цей НФ."""
        recipe = self.get_object()
        ids = RecipeLine.objects.filter(semi=recipe).values_list("version__recipe_id", flat=True).distinct()
        qs = self.get_queryset().filter(id__in=ids)
        return Response([{"id": r.id, "name": r.name, "kind": r.kind, "scope": r.scope} for r in qs])


class RecipeVersionViewSet(ExportMixin, viewsets.ModelViewSet):
    queryset = RecipeVersion.objects.all()
    serializer_class = RecipeVersionSerializer
    export_specs = {"drafts": exports.DRAFTS, "list": exports.VERSIONS}
    write_perm = "recipe.edit"
    action_perms = {
        "approve": "recipe.approve",
        "reject": "recipe.approve",
        "drafts": "view",
        "drafts_summary": "view",
        "approve_drafts": "recipe.approve",
    }
    filterset_fields = ["recipe", "status"]

    @extend_schema(
        parameters=[
            OpenApiParameter("ready", bool, description="true — готові до затвердження, false — із зауваженнями"),
            OpenApiParameter("reason", str, description="код причини з drafts-summary"),
            OpenApiParameter("search", str),
            OpenApiParameter("page", int),
            OpenApiParameter("refresh", bool, description="перерахувати, не чекаючи кешу (5 хв)"),
            OpenApiParameter("sort", str, description="output — спершу ті, яких випускають найбільше (дані 1С)"),
        ],
        responses=DraftRowSerializer(many=True),
    )
    @action(detail=False, methods=["get"])
    def drafts(self, request: Request) -> Response:
        """Розбір чернеток виробничих рецептур: які готові до затвердження, а які мають зауваження."""
        p = request.query_params
        rows = draft_review(fresh=p.get("refresh") in ("1", "true"))
        if p.get("ready") in ("1", "true"):
            rows = [r for r in rows if r["ready"]]
        elif p.get("ready") in ("0", "false"):
            rows = [r for r in rows if not r["ready"]]
        if p.get("reason"):
            rows = [r for r in rows if any(issue_base(c) == p["reason"] for c in r["issues"])]
        if p.get("search"):
            needle = p["search"].strip().lower()
            rows = [r for r in rows if needle in str(r["name"]).lower()]
        if p.get("sort") == "output":  # the most produced first: they are worth approving first
            rows = sorted(rows, key=lambda r: -Decimal(r.get("output_month") or 0))
        page = self.paginate_queryset(rows) or []
        data = [
            {
                **r,
                "issues": list(dict.fromkeys(issue_text(c) for c in r["issues"]))[:5],
                "issue_count": len(r["issues"]),
            }
            for r in page
        ]
        return self.get_paginated_response(DraftRowSerializer(data, many=True).data)

    @extend_schema(responses=DraftSummarySerializer)
    @action(detail=False, methods=["get"], url_path="drafts-summary")
    def drafts_summary(self, request: Request) -> Response:
        """Скільки чернеток готові до затвердження і чому решта — ні (найчастіші причини)."""
        rows = draft_review()
        reasons: Counter[str] = Counter()
        for r in rows:
            reasons.update({issue_base(c) for c in r["issues"]})
        ready = sum(1 for r in rows if r["ready"])
        return Response(
            DraftSummarySerializer(
                {
                    "total": len(rows),
                    "ready": ready,
                    "with_issues": len(rows) - ready,
                    "reasons": [
                        {"code": code, "text": issue_text(code), "count": n} for code, n in reasons.most_common()
                    ],
                }
            ).data
        )

    @extend_schema(request=ApproveDraftsSerializer, responses=ApproveDraftsResultSerializer)
    @action(detail=False, methods=["post"], url_path="approve-drafts")
    def approve_drafts(self, request: Request) -> Response:
        """Масове затвердження готових чернеток (головний технолог). Без `versions` — усі готові."""
        s = ApproveDraftsSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        result = services.approve_drafts(s.validated_data.get("versions"), request_user(request))
        return Response(ApproveDraftsResultSerializer(result).data)

    def get_queryset(self) -> QuerySet[RecipeVersion]:
        if getattr(self, "swagger_fake_view", False):
            return RecipeVersion.objects.none()
        return versions_for(request_user(self.request))

    def _respond(self, version: RecipeVersion, status: int = 200) -> Response:
        version = self.get_queryset().get(pk=version.pk)
        return Response(self.get_serializer(version).data, status=status)

    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        data = dict(s.validated_data)
        recipe, lines = data.pop("recipe"), data.pop("lines", [])
        if recipe.scope == "LAB" and not request_user(request).has_role_perm("view.lab"):
            raise serializers.ValidationError({"recipe": _("Рецептуру не знайдено.")})
        return self._respond(services.create_version(recipe, data, lines, request_user(request)), 201)

    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        version = self.get_object()
        s = self.get_serializer(version, data=request.data, partial=kwargs.get("partial", False))
        s.is_valid(raise_exception=True)
        data = dict(s.validated_data)
        data.pop("recipe", None)
        lines = data.pop("lines", None)
        return self._respond(services.update_version(version, data, lines, request_user(request)))

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        services.delete_version(self.get_object(), request_user(request))
        return Response(status=204)

    @action(detail=True, methods=["post"])
    def submit(self, request: Request, pk: str | None = None) -> Response:
        return self._respond(services.submit_version(self.get_object(), request_user(request)))

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        return self._respond(services.approve_version(self.get_object(), request_user(request)))

    @action(detail=True, methods=["post"])
    def reject(self, request: Request, pk: str | None = None) -> Response:
        return self._respond(
            services.reject_version(self.get_object(), request_user(request), request_body(request).get("reason", ""))
        )

    @action(detail=True, methods=["post"], url_path="new-version")
    def new_version(self, request: Request, pk: str | None = None) -> Response:
        return self._respond(services.copy_version(self.get_object(), request_user(request)), 201)


class TrialBakeViewSet(AuditedModelMixin, viewsets.ModelViewSet):
    queryset = TrialBake.objects.select_related("recipe")
    serializer_class = TrialBakeSerializer
    read_perm = "view.lab"
    write_perm = "recipe.edit"
    filterset_fields = ["recipe"]

    def perform_create(self, serializer: BaseSerializer[Any]) -> None:
        serializer.validated_data["created_by"] = request_user(self.request)
        super().perform_create(serializer)
