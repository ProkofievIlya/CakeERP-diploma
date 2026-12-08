"""Адмінка Django для довідника сировини: картки, синоніми, історія цін.

Категорії (модель Category) в адмінці не показуються: їх заповнював лише старий імпорт CakeLab, а з 1С групу
сировини приносить поле `group_1c`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib import admin
from django.db.models import OuterRef, Q, QuerySet, Subquery
from django.http import HttpRequest
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from apps.core.admin import SoftDeleteAdmin
from apps.core.audit import log

from .models import Ingredient, IngredientAlias, Price


class PriceInline(admin.TabularInline):
    model = Price
    extra = 0
    fields = ("date", "supplier", "price", "unit", "source", "doc")
    ordering = ("-date",)
    show_change_link = True

    def get_queryset(self, request: HttpRequest) -> QuerySet[Price]:
        return super().get_queryset(request).filter(deleted_at__isnull=True)


class AliasInline(admin.TabularInline):
    model = IngredientAlias
    extra = 0
    fields = ("name", "alias_key", "source", "confirmed")


class NutritionFilter(admin.SimpleListFilter):
    """Чи заповнено харчову цінність сировини (ккал, білки, жири, вуглеводи на 100 г) — для етикетки виробів."""

    title = _l("Харчова цінність")
    parameter_name = "nutrition"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, Any]]:
        return [("filled", _l("Заповнено")), ("empty", _l("Не заповнено"))]

    def queryset(self, request: HttpRequest, queryset: QuerySet[Any]) -> QuerySet[Any]:
        filled = Q(protein__isnull=False, fat__isnull=False, carbs__isnull=False)
        if self.value() == "filled":
            return queryset.filter(filled)
        if self.value() == "empty":
            return queryset.exclude(filled)
        return queryset


class PriceFilter(admin.SimpleListFilter):
    """Сировина без жодної ціни дає «неповну собівартість» — її треба бачити окремо."""

    title = _l("ціна")
    parameter_name = "priced"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, Any]]:
        return [("no", _l("Без ціни")), ("yes", _l("З ціною"))]

    def queryset(self, request: HttpRequest, queryset: QuerySet[Any]) -> QuerySet[Any]:
        if self.value() == "no":
            return queryset.filter(last_price__isnull=True)
        if self.value() == "yes":
            return queryset.filter(last_price__isnull=False)
        return queryset


@admin.register(Ingredient)
class IngredientAdmin(SoftDeleteAdmin):
    """Картка сировини: остання ціна підтягується одним підзапитом (без N+1), харчова цінність — фільтром."""

    list_display = ("name", "kind", "unit", "group_1c", "price_display", "has_nutrition", "code_1c", "needs_review")
    list_display_links = ("name",)
    list_filter = ("kind", "unit", "needs_review", "allergens_verified", NutritionFilter, PriceFilter)
    search_fields = ("name", "code_1c", "ean", "aliases__name")
    list_per_page = 50
    show_full_result_count = False
    readonly_fields = ("external_id", "created_at", "updated_at", "deleted_at")
    fieldsets = (
        (None, {"fields": ("name", "kind", "unit", "unit_mass_g", "waste_pct", "needs_review", "note")}),
        (_l("1С"), {"fields": ("code_1c", "group_1c", "external_id", "ean")}),
        (
            _l("Харчова цінність на 100 г"),
            {"fields": ("protein", "fat", "sat_fat", "carbs", "sugar_pct", "fiber", "salt", "dry_matter_pct")},
        ),
        (
            _l("Етикетка"),
            {"fields": ("label_name", "composition", "allergens", "allergens_verified", "storage", "shelf_life_days")},
        ),
        (_l("Службове"), {"classes": ("collapse",), "fields": ("created_at", "updated_at", "deleted_at")}),
    )
    inlines = [AliasInline, PriceInline]
    actions = [*SoftDeleteAdmin.actions, "mark_reviewed", "mark_needs_review"]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Any]:
        last = Price.objects.filter(ingredient=OuterRef("pk"), deleted_at__isnull=True).order_by("-date", "-id")
        qs: QuerySet[Any] = super().get_queryset(request)
        annotated: QuerySet[Any] = qs.annotate(last_price=Subquery(last.values("price")[:1]))
        return annotated

    @admin.display(description=_l("остання ціна"), ordering="last_price")
    def price_display(self, obj: Any) -> str:
        price: Decimal | None = obj.last_price
        return "—" if price is None else f"{price:.2f}"

    @admin.display(description=_l("Харчова цінність"), boolean=True)
    def has_nutrition(self, obj: Ingredient) -> bool:
        return None not in (obj.protein, obj.fat, obj.carbs)

    def _set_review(self, request: HttpRequest, queryset: QuerySet[Any], value: bool) -> None:
        done = 0
        for ing in queryset.exclude(needs_review=value):
            ing.needs_review = value
            ing.save(update_fields=["needs_review", "updated_at"])
            log(request.user, ing, "update", after={"needs_review": str(value)})
            done += 1
        self.message_user(request, _("Змінено карток: %(n)d.") % {"n": done})

    @admin.action(description=_l("Позначити перевіреними"))
    def mark_reviewed(self, request: HttpRequest, queryset: QuerySet[Any]) -> None:
        self._set_review(request, queryset, False)

    @admin.action(description=_l("Позначити «потребує перевірки»"))
    def mark_needs_review(self, request: HttpRequest, queryset: QuerySet[Any]) -> None:
        self._set_review(request, queryset, True)


@admin.register(Price)
class PriceAdmin(SoftDeleteAdmin):
    """Історія цін: пошук за сировиною, постачальником і документом, навігація за датами."""

    list_display = ("ingredient", "date", "price", "unit", "supplier", "source", "doc", "unit_confirmed")
    list_filter = ("source", "unit_confirmed", "unit_check")
    search_fields = ("ingredient__name", "supplier", "doc")
    date_hierarchy = "date"
    list_select_related = ("ingredient",)
    autocomplete_fields = ("ingredient",)
    readonly_fields = ("created_by",)
    list_per_page = 50
    show_full_result_count = False
