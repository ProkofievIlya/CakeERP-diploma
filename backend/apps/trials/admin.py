"""Адмінка проробок: сценарії «що-якщо» зі складом і акти списання на проробку.

Проробка не змінює рецептуру: її склад і ціни правлять тут або на сайті. Проведений акт списання — документ
для 1С, тому в адмінці він лише для читання (провести чи скасувати можна тільки на сайті, через сервіс).
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.core.admin import SoftDeleteAdmin

from .models import Scenario, ScenarioLine, ScenarioSupplier, WriteOff, WriteOffLine


class ScenarioLineInline(admin.TabularInline):
    """Склад проробки — як у рецептурі, плюс «ціна для сценарію» (порожньо — ціна з 1С)."""

    model = ScenarioLine
    extra = 0
    fields = ("pos", "type", "ingredient", "semi", "qty", "unit", "waste_pct", "price")
    autocomplete_fields = ("ingredient", "semi")


class ScenarioSupplierInline(admin.TabularInline):
    """Сировина в проробці від іншого постачальника (ціну запам'ятовано на момент вибору)."""

    model = ScenarioSupplier
    extra = 0
    fields = ("ingredient", "supplier", "price", "price_date")
    autocomplete_fields = ("ingredient",)


@admin.register(Scenario)
class ScenarioAdmin(SoftDeleteAdmin):
    list_display = ["name", "recipe", "status", "yield_g", "created_by", "updated_at"]
    list_filter = ["status"]
    search_fields = ["name", "recipe__name"]
    list_select_related = ["recipe", "created_by"]
    autocomplete_fields = ["recipe"]
    readonly_fields = ["created_by", "created_at", "updated_at", "deleted_at"]
    inlines = [ScenarioLineInline, ScenarioSupplierInline]


class WriteOffLineInline(admin.TabularInline):
    """Рядки акта рахує сервіс (маса заміса × норми); у адмінці лише перегляд."""

    model = WriteOffLine
    extra = 0
    fields = ("ingredient", "qty", "unit", "price", "amount")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(WriteOff)
class WriteOffAdmin(SoftDeleteAdmin):
    list_display = ["number", "date", "recipe", "batch_g", "status"]
    list_filter = ["status"]
    search_fields = ["number", "recipe__name", "purpose"]
    list_select_related = ["recipe"]
    date_hierarchy = "date"
    autocomplete_fields = ["recipe"]
    inlines = [WriteOffLineInline]

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:
        # number and status are set by posting on the site; a posted act is a document for 1C and is never edited
        if obj is not None and obj.status != "DRAFT":
            return [f.name for f in obj._meta.fields]
        return ["number", "status", "created_by", "posted_at", "posted_by", "created_at", "updated_at", "deleted_at"]
