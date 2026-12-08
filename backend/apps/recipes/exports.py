"""Вивантаження списків рецептур у PDF і Excel (`?format=pdf|xlsx`): реєстр, калькуляції, чернетки."""

from typing import Any

from django.utils.translation import gettext_lazy as _l

from apps.core.export import Col, Meta, Part, Spec

from .models import KINDS, LAB_STATUS, PROD_STATUS, SCOPES, VERSION_STATUS, Recipe

STATUS = {**PROD_STATUS, **LAB_STATUS}
BASIS = {"pcs": _l("шт"), "kg": _l("кг")}


def _complete(r: Any) -> Any:
    return _l("повна") if r.get("complete") else _l("неповна")


def _version_no(r: Any) -> Any:
    v = r.get("current_version")
    return v.get("no") if v else None


def _version_status(r: Any) -> Any:
    v = r.get("current_version")
    return VERSION_STATUS.get(v.get("status"), v.get("status")) if v else None


def _recipe(request: Any, data: Any) -> Meta:
    """«Рецептура: назва» для звітів однієї рецептури (id — з адреси або з параметра `recipe`)."""
    ctx = getattr(request, "parser_context", None) or {}
    pk = str((ctx.get("kwargs") or {}).get("pk") or request.query_params.get("recipe", ""))
    name = Recipe.all_objects.filter(pk=int(pk)).values_list("name", flat=True).first() if pk.isdigit() else None
    return [(_l("Рецептура"), name)] if name else []


RECIPES = Spec(
    title=_l("Рецептури"),
    filename="retseptury",
    filters={
        "search": _l("Пошук"),
        "kind": (_l("Вид"), KINDS),
        "scope": (_l("Розділ"), SCOPES),
        "status": (_l("Статус"), STATUS),
    },
    parts=(
        Part(
            cols=(
                Col("name", _l("Найменування"), width=44),
                Col("code", _l("Код"), width=12),
                Col("kind", _l("Вид"), choices=KINDS),
                Col("scope", _l("Розділ"), choices=SCOPES),
                Col("status", _l("Статус"), choices=STATUS),
                Col("category_name", _l("Категорія"), width=18),
                Col(_version_no, _l("Версія"), "int", width=8),
                Col(_version_status, _l("Статус версії")),
                Col("piece_mass_g", _l("Маса 1 шт, г"), "num", width=11),
                Col("ean", _l("Штрихкод"), width=15),
                Col("shelf_life_hours", _l("Термін придатності, год"), "int", width=12),
            ),
        ),
    ),
)

COSTING = Spec(
    title=_l("Калькуляції"),
    filename="kalkuliatsii",
    filters={"search": _l("Пошук"), "kind": (_l("Вид"), KINDS)},
    parts=(
        Part(
            cols=(
                Col("name", _l("Найменування"), width=44),
                Col("kind", _l("Вид"), choices=KINDS),
                Col("version", _l("Версія"), "int", width=8),
                Col("version_status", _l("Статус версії"), choices=VERSION_STATUS),
                Col(_complete, _l("Розрахунок"), width=11),
                Col("issues", _l("Зауважень"), "int", width=10),
                Col("cost_per_kg", _l("Собівартість за 1 кг, ₴"), "money"),
                Col("full_cost", _l("Повна собівартість, ₴"), "money"),
                Col("basis", _l("Одиниця"), choices=BASIS, width=9),
                Col("actual_price", _l("Ціна продажу без ПДВ, ₴"), "money", width=12),
                Col("price_type", _l("Тип ціни в 1С"), width=16),
                Col("margin_pct", _l("Маржа, %"), "pct", width=9),
                Col("breakeven_pct", _l("Запас до збитку, %"), "pct", width=10),
            ),
            warn=lambda r: not r.get("complete"),
        ),
    ),
)

RISK_LEVELS = {
    "LOSS": _l("Збиток уже зараз"),
    "RISK": _l("Стане збитковим"),
    "OK": _l("Лишиться прибутковим"),
    "UNKNOWN": _l("Невідомо"),
}


def _raise_meta(request: Any, data: Any) -> Meta:
    p = request.query_params
    pack = _l("сировина й пакування") if p.get("pack") in ("1", "true", "True") else _l("сировина")
    return [(_l("Подорожчання, %"), p.get("raise_pct") or "10"), (_l("Що дорожчає"), pack)]


MARGIN_RISK = Spec(
    title=_l("Маржа й подорожчання сировини"),
    filename="marzha-podorozhchannia",
    filters={"price_type": _l("Тип ціни"), "level": (_l("Стан"), RISK_LEVELS), "search": _l("Пошук")},
    meta=_raise_meta,
    landscape=True,
    parts=(
        Part(
            cols=(
                Col("name", _l("Виріб"), width=40),
                Col("level", _l("Стан"), choices=RISK_LEVELS, width=16),
                Col("basis", _l("Одиниця"), choices=BASIS, width=8),
                Col("price_type", _l("Тип ціни в 1С"), width=16),
                Col("price", _l("Ціна без ПДВ, ₴"), "money", width=11),
                Col("full_cost", _l("Повна собівартість, ₴"), "money", width=12),
                Col("margin_pct", _l("Маржа, %"), "pct", width=9),
                Col("margin_after_pct", _l("Маржа після, %"), "pct", width=10),
                Col("breakeven_pct", _l("Запас до збитку, %"), "pct", width=10),
                Col("monthly_qty", _l("Випуск за місяць"), "num", width=11),
                Col("monthly_margin", _l("Маржа за місяць, ₴"), "money", width=12),
                Col("monthly_extra_cost", _l("Подорожчання за місяць, ₴"), "money", width=13),
            ),
            warn=lambda r: r.get("level") in ("LOSS", "RISK"),
        ),
    ),
)

DRAFTS = Spec(
    title=_l("Чернетки рецептур"),
    filename="chernetky",
    filters={"search": _l("Пошук"), "reason": _l("Причина")},
    parts=(
        Part(
            cols=(
                Col("name", _l("Найменування"), width=40),
                Col("kind", _l("Вид"), choices=KINDS),
                Col("no", _l("Версія"), "int", width=8),
                Col("ready", _l("Готова до затвердження"), "bool", width=12),
                Col("issue_count", _l("Зауважень"), "int", width=10),
                Col("issues", _l("Зауваження"), width=50),
                Col("output_month", _l("Випуск за місяць"), "num", width=12),
                Col("output_unit", _l("Одиниця"), choices=BASIS, width=9),
                Col("comment", _l("Звідки"), width=24),
            ),
            warn=lambda r: not r.get("ready"),
        ),
    ),
)

OUTPUT = Spec(
    title=_l("Випуск з 1С за місяцями"),
    filename="vypusk",
    meta=_recipe,
    parts=(
        Part(
            cols=(
                Col("month", _l("Місяць"), "date", width=12),
                Col("qty", _l("Кількість"), "num", width=12),
                Col("unit", _l("Одиниця"), choices=BASIS, width=9),
                Col("kg", _l("У кг"), "num", width=12),
            ),
            path="months",
        ),
    ),
)

VERSIONS = Spec(
    title=_l("Версії рецептури"),
    filename="versii",
    meta=_recipe,
    parts=(
        Part(
            cols=(
                Col("no", _l("Версія"), "int", width=8),
                Col("status", _l("Статус"), choices=VERSION_STATUS, width=14),
                Col("yield_g", _l("Вихід, г"), "num", width=11),
                Col("created_at", _l("Створено"), "datetime", width=15),
                Col("created_by_name", _l("Автор"), width=20),
                Col("approved_at", _l("Затверджено"), "datetime", width=15),
                Col("approved_by_name", _l("Затвердив"), width=20),
                Col("comment", _l("Коментар"), width=34),
            ),
        ),
    ),
)
