"""Адмінка Django для рецептур: картки, версії зі складом і калькуляцією.

Затверджену («чинну») і замінену версію змінити не можна — ні поля, ні рядки складу: це правило
діє і в API (apps/recipes/services.py), і тут.
"""

from __future__ import annotations

import csv
from typing import Any

from django.contrib import admin
from django.db.models import Count, Max, Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from apps.core.admin import AuditedAdmin, SoftDeleteAdmin

from .models import Recipe, RecipeLine, RecipeVersion
from .selectors import calc_for, issue_text

LOCKED = {"APPROVED", "SUPERSEDED"}


class LineInline(admin.TabularInline):
    """Склад версії рядками просто на сторінці версії; у затвердженій версії рядки лише для читання."""

    model = RecipeLine
    extra = 0
    fields = ("pos", "type", "ingredient", "semi", "qty", "unit", "waste_pct")
    autocomplete_fields = ("ingredient", "semi")

    def _locked(self, obj: RecipeVersion | None) -> bool:
        return obj is not None and obj.status in LOCKED

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return not self._locked(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return not self._locked(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return not self._locked(obj) and super().has_delete_permission(request, obj)


class VersionInline(admin.TabularInline):
    """Версії на картці рецептури — лише перелік із переходом до версії."""

    model = RecipeVersion
    extra = 0
    fields = ("no", "status", "yield_g", "approved_at")
    readonly_fields = fields
    show_change_link = True
    can_delete = False

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(RecipeVersion)
class RecipeVersionAdmin(AuditedAdmin):
    """Версія рецептури: склад (inline), калькуляція за calc.py; затверджена й замінена — лише для читання."""

    list_display = ("recipe", "no", "status", "yield_g", "lines_count", "approved_at", "approved_by")
    list_filter = ("status", "recipe__kind", "recipe__scope")
    search_fields = ("recipe__name", "recipe__code")
    list_select_related = ("recipe", "approved_by")
    autocomplete_fields = ("recipe",)
    date_hierarchy = "approved_at"
    list_per_page = 50
    show_full_result_count = False
    inlines = [LineInline]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Any]:
        qs: QuerySet[Any] = super().get_queryset(request)
        annotated: QuerySet[Any] = qs.annotate(n_lines=Count("lines"))
        return annotated

    @admin.display(description=_l("рядків"), ordering="n_lines")
    def lines_count(self, obj: Any) -> int:
        return int(obj.n_lines)

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        # status changes only through the approval flow of the app (rules: lab semis, approval rights)
        base = ("status", "created_by", "created_at", "submitted_at", "approved_at", "approved_by", "costing")
        if obj is not None and obj.status in LOCKED:
            return [*(f.name for f in obj._meta.fields), "costing"]
        return base

    @admin.display(description=_l("Калькуляція"))
    def costing(self, obj: RecipeVersion) -> str:
        """Собівартість версії тими самими чистими функціями, що й API (recipes/calc.py), за сьогоднішніми цінами."""
        if obj.pk is None:
            return "—"
        res, _resolver = calc_for(obj.recipe, obj)
        if res.cost_per_kg is None:
            head = _("Собівартість не розраховано")
        else:
            head = _("Собівартість: %(cost)s ₴ за 1 кг, вихід %(y)s г") % {
                "cost": f"{res.cost_per_kg:.2f}",
                "y": f"{res.yield_g:.0f}",
            }
        if res.complete:
            return format_html("{}", head)
        reasons = format_html_join("", "<li>{}</li>", ((issue_text(code),) for code in res.issues))
        return format_html("{}<br><b>{}</b><ul>{}</ul>", head, _("Неповна собівартість:"), reasons)

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class ApprovedFilter(admin.SimpleListFilter):
    """Чи є в рецептури чинна версія (виробництво працює лише за нею)."""

    title = _l("чинна версія")
    parameter_name = "approved"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, Any]]:
        return [("yes", _l("Є")), ("no", _l("Немає"))]

    def queryset(self, request: HttpRequest, queryset: QuerySet[Any]) -> QuerySet[Any]:
        if self.value() == "yes":
            return queryset.filter(approved_no__isnull=False)
        if self.value() == "no":
            return queryset.filter(approved_no__isnull=True)
        return queryset


@admin.register(Recipe)
class RecipeAdmin(SoftDeleteAdmin):
    list_display = ("name", "kind", "scope", "status", "group_1c", "approved_display", "versions", "workshop_link")
    list_filter = ("kind", "scope", "status", ApprovedFilter)
    search_fields = ("name", "code", "ean", "external_id")
    list_per_page = 50
    show_full_result_count = False
    readonly_fields = ("external_id", "created_at", "updated_at", "deleted_at")
    fieldsets = (
        (None, {"fields": ("name", "kind", "scope", "status", "code", "ean")}),
        (_l("Партія й шматок"), {"fields": ("piece_mass_g", "pcs_per_batch", "storage", "shelf_life_hours")}),
        (
            _l("Ціноутворення"),
            {"fields": ("overhead_pct", "markup_pct", "actual_price", "manual_cost_per_kg")},
        ),
        (_l("Етикетка"), {"fields": ("may_contain",)}),
        (_l("1С"), {"fields": ("origin", "external_id", "group_1c", "brand")}),
        (_l("Службове"), {"classes": ("collapse",), "fields": ("created_at", "updated_at", "deleted_at")}),
    )
    inlines = [VersionInline]
    actions = [*SoftDeleteAdmin.actions, "export_csv"]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Any]:
        qs: QuerySet[Any] = super().get_queryset(request)
        annotated: QuerySet[Any] = qs.annotate(
            n_versions=Count("versions", distinct=True),
            approved_no=Max("versions__no", filter=Q(versions__status="APPROVED")),
        )
        return annotated

    @admin.display(description=_l("чинна версія"), ordering="approved_no")
    def approved_display(self, obj: Any) -> str:
        return "—" if obj.approved_no is None else f"№ {obj.approved_no}"

    @admin.display(description=_l("версій"), ordering="n_versions")
    def versions(self, obj: Any) -> int:
        return int(obj.n_versions)

    @admin.display(description=_l("цех"))
    def workshop_link(self, obj: Recipe) -> str:
        if obj.scope != "PRODUCTION":
            return "—"
        return format_html('<a href="{}" target="_blank">{}</a>', reverse("workshop:recipe", args=[obj.pk]), "↗")

    @admin.action(description=_l("Вивантажити в CSV"))
    def export_csv(self, request: HttpRequest, queryset: QuerySet[Any]) -> HttpResponse:
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="recipes.csv"'
        response.write("\ufeff")  # Excel opens UTF-8 with a BOM correctly
        writer = csv.writer(response, delimiter=";")
        writer.writerow(
            ["id", _("Найменування"), _("Код"), _("Вид"), _("Контур"), _("Статус"), _("Чинна версія"), "EAN"]
        )
        for r in queryset:
            no = "" if r.approved_no is None else r.approved_no
            row = [r.pk, r.name, r.code, r.get_kind_display(), r.get_scope_display(), r.get_status_display(), no]
            writer.writerow([*row, r.ean])
        return response
