"""Вивантаження звітів аналітики в PDF і Excel (`?format=pdf|xlsx`): зміни, динаміка, постачальники."""

from typing import Any

from django.utils.translation import gettext_lazy as _l

from apps.catalog.domain import UNITS
from apps.catalog.models import Ingredient
from apps.core.export import Col, Meta, Part, Spec
from apps.recipes.models import KINDS, Recipe

LEVELS = {
    "STABLE": _l("стабільні"),
    "MODERATE": _l("помірні"),
    "VOLATILE": _l("нестабільні"),
    "UNKNOWN": _l("мало закупівель"),
}
PERIOD = {"date_from": _l("З"), "date_to": _l("По")}


def _named(model: type[Ingredient] | type[Recipe], request: Any, param: str, label: Any) -> Meta:
    """Рядок «Сировина: назва» за id з параметра запиту (у звіті — назва, а не номер)."""
    pk = str(request.query_params.get(param, ""))
    name = model.all_objects.filter(pk=int(pk)).values_list("name", flat=True).first() if pk.isdigit() else None
    return [(label, name)] if name else []


CHANGES = Spec(
    title=_l("Зміни цін і собівартості"),
    filename="zminy",
    filters=PERIOD,
    parts=(
        Part(
            title=_l("Зміни закупівельних цін"),
            path="prices",
            cols=(
                Col("ingredient", _l("Сировина"), width=38),
                Col("unit", _l("Одиниця"), choices=UNITS, width=9),
                Col("first_date", _l("Перша дата"), "date", width=11),
                Col("first_price", _l("Перша ціна, ₴"), "money", width=12),
                Col("last_date", _l("Остання дата"), "date", width=11),
                Col("last_price", _l("Остання ціна, ₴"), "money", width=12),
                Col("change_pct", _l("Зміна, %"), "pct", width=9),
                Col("changes", _l("Закупівель"), "int", width=10),
            ),
        ),
        Part(
            title=_l("Зміни планової собівартості, за 1 кг"),
            path="costs",
            cols=(
                Col("recipe", _l("Рецептура"), width=44),
                Col("kind", _l("Вид"), choices=KINDS, width=14),
                Col("first_cost", _l("На початок, ₴"), "money", width=12),
                Col("last_cost", _l("На кінець, ₴"), "money", width=12),
                Col("change_pct", _l("Зміна, %"), "pct", width=9),
            ),
        ),
    ),
)

PRICE_HISTORY = Spec(
    title=_l("Динаміка закупівельної ціни"),
    filename="dynamika-tsiny",
    filters={"days": _l("Днів")},
    meta=lambda request, data: _named(Ingredient, request, "ingredient", _l("Сировина")),
    parts=(
        Part(
            cols=(
                Col("date", _l("Дата"), "date", width=12),
                Col("price", _l("Середня ціна, ₴"), "money", width=14),
                Col("min_price", _l("Мінімальна, ₴"), "money", width=14),
                Col("max_price", _l("Максимальна, ₴"), "money", width=14),
            )
        ),
    ),
)

COST_HISTORY = Spec(
    title=_l("Динаміка собівартості 1 кг"),
    filename="dynamika-sobivartosti",
    filters={"days": _l("Днів")},
    meta=lambda request, data: _named(Recipe, request, "recipe", _l("Рецептура")),
    parts=(
        Part(
            cols=(
                Col("date", _l("Дата"), "date", width=12),
                Col("cost_per_kg", _l("Собівартість 1 кг, ₴"), "money", width=14),
                Col("complete", _l("Повна"), "bool", width=8),
            )
        ),
    ),
)


def _versions(r: Any) -> str:
    return ", ".join(str(v.get("no")) for v in r.get("versions") or [])


COST_EXPLAIN = Spec(
    title=_l("Чому змінилася собівартість"),
    filename="chomu-zminylas-sobivartist",
    filters=PERIOD,
    parts=(
        Part(
            title=_l("Підсумок"),
            path=".",
            cols=(
                Col("name", _l("Рецептура"), width=36),
                Col("cost_from", _l("На початок, ₴"), "money", width=12),
                Col("cost_to", _l("На кінець, ₴"), "money", width=12),
                Col("delta", _l("Зміна, ₴"), "money", width=10),
                Col("change_pct", _l("Зміна, %"), "pct", width=9),
                Col("other", _l("Не пояснено цінами, ₴"), "money", width=12),
                Col("output_kg_month", _l("Випуск за місяць, кг"), "num", width=12),
                Col("impact_month", _l("Вплив за місяць, ₴"), "money", width=12),
                Col(_versions, _l("Нові версії"), width=10),
            ),
        ),
        Part(
            title=_l("Внесок цін сировини"),
            path="factors",
            cols=(
                Col("name", _l("Сировина"), width=36),
                Col("qty", _l("На 1 кг виробу"), "num", width=11),
                Col("unit", _l("Одиниця"), choices=UNITS, width=9),
                Col("price_from", _l("Ціна на початок, ₴"), "money", width=12),
                Col("price_to", _l("Ціна на кінець, ₴"), "money", width=12),
                Col("effect", _l("Зміна 1 кг, ₴"), "money", width=11),
                Col("share_pct", _l("Частка, %"), "pct", width=9),
            ),
        ),
    ),
)

SUPPLIERS = Spec(
    title=_l("Надійність постачальників"),
    filename="nadiinist-postachalnykiv",
    filters=PERIOD,
    parts=(
        Part(
            cols=(
                Col("supplier", _l("Постачальник"), width=34),
                Col("level", _l("Ціни"), choices=LEVELS, width=14),
                Col("cv_pct", _l("Коливання, %"), "pct", width=11),
                Col("ingredients", _l("Сировини"), "int", width=9),
                Col("purchases", _l("Закупівель"), "int", width=10),
                Col("rises", _l("Підвищень"), "int", width=10),
                Col("falls", _l("Знижень"), "int", width=9),
                Col("avg_change_pct", _l("Середня зміна, %"), "pct", width=11),
                Col("last_date", _l("Остання закупівля"), "date", width=12),
            )
        ),
    ),
)

SUPPLIER_HISTORY = Spec(
    title=_l("Закупівлі постачальника"),
    filename="zakupivli-postachalnyka",
    filters={"supplier": _l("Постачальник"), **PERIOD},
    parts=(
        Part(
            cols=(
                Col("ingredient", _l("Сировина"), width=36),
                Col("unit", _l("Одиниця"), choices=UNITS, width=9),
                Col("count", _l("Закупівель"), "int", width=10),
                Col("first_price", _l("Перша ціна, ₴"), "money", width=12),
                Col("last_price", _l("Остання ціна, ₴"), "money", width=12),
                Col("last_date", _l("Остання дата"), "date", width=11),
                Col("change_pct", _l("Зміна, %"), "pct", width=9),
                Col("max_rise_pct", _l("Найбільше підвищення, %"), "pct", width=12),
                Col("level", _l("Ціни"), choices=LEVELS, width=14),
            )
        ),
    ),
)
