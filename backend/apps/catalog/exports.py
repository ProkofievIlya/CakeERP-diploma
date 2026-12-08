"""Вивантаження списків сировини й цін у PDF і Excel (`?format=pdf|xlsx`)."""

from typing import Any

from django.utils.translation import gettext_lazy as _l

from apps.core.export import Col, Part, Spec

from .domain import ITEM_KINDS, UNITS
from .models import UNIT_CHECKS

MISSING = {
    "price": _l("ціни"),
    "nutrition": _l("харчової цінності"),
    "label_name": _l("назви для етикетки"),
    "allergens": _l("перевірених алергенів"),
}
ONLY = {
    "multi": _l("два й більше постачальники"),
    "rose": _l("хтось підняв ціну"),
    "cheaper": _l("є дешевший"),
}

INGREDIENTS = Spec(
    title=_l("Сировина"),
    filename="syrovyna",
    filters={"search": _l("Пошук"), "kind": (_l("Вид"), ITEM_KINDS), "missing": (_l("Бракує"), MISSING)},
    parts=(
        Part(
            cols=(
                Col("name", _l("Найменування"), width=40),
                Col("kind", _l("Вид"), choices=ITEM_KINDS, width=16),
                Col("category_name", _l("Категорія"), width=16),
                Col("unit", _l("Одиниця"), choices=UNITS, width=9),
                Col("current_price", _l("Ціна, ₴"), "money", width=11),
                Col("protein", _l("Білки, г"), "num", width=9),
                Col("fat", _l("Жири, г"), "num", width=9),
                Col("carbs", _l("Вуглеводи, г"), "num", width=10),
                Col("dry_matter_pct", _l("СР, %"), "num", width=8),
                Col("allergens", _l("Алергени"), width=18),
                Col("code_1c", _l("Код 1С"), width=11),
            ),
        ),
    ),
)


def _price_unit(r: Any) -> Any:
    return UNITS.get(r.get("ingredient_unit") or "", r.get("ingredient_unit"))


PRICES = Spec(
    title=_l("Ціни сировини"),
    filename="tsiny",
    parts=(
        Part(
            cols=(
                Col("date", _l("Дата"), "date", width=11),
                Col("ingredient_name", _l("Сировина"), width=36),
                Col("supplier_name", _l("Постачальник"), width=26),
                Col("price", _l("Ціна, ₴"), "money", width=11),
                Col(_price_unit, _l("За одиницю"), width=9),
                Col("source_price", _l("Ціна в документі, ₴"), "money", width=12),
                Col("unit", _l("Одиниця в документі"), width=11),
                Col("typical_price", _l("Типова ціна, ₴"), "money", width=11),
                Col("unit_check", _l("Перевірка одиниці"), choices=UNIT_CHECKS, width=20),
                Col("doc", _l("Документ"), width=16),
            ),
        ),
    ),
)


def _suppliers(r: Any) -> str:
    return "; ".join(f"{s.get('supplier', '')} — {s.get('last_price') or '?'}" for s in r.get("suppliers") or [])


SUPPLIER_COMPARISON = Spec(
    title=_l("Порівняння постачальників"),
    filename="postachalnyky",
    filters={"search": _l("Пошук"), "only": (_l("Відбір"), ONLY)},
    parts=(
        Part(
            cols=(
                Col("name", _l("Сировина"), width=36),
                Col("unit", _l("Одиниця"), choices=UNITS, width=9),
                Col("current_price", _l("Ціна собівартості, ₴"), "money", width=12),
                Col("best_supplier", _l("Найдешевший"), width=24),
                Col("best_price", _l("Його ціна, ₴"), "money", width=11),
                Col("best_diff_pct", _l("Різниця, %"), "pct", width=9),
                Col("usage_month", _l("Потреба за місяць"), "num", width=11),
                Col("best_effect_month", _l("Зміна витрат за місяць, ₴"), "money", width=13),
                Col("fresh_count", _l("Актуальних постачальників"), "int", width=11),
                Col("rose", _l("Підняли ціну"), width=22),
                Col(_suppliers, _l("Постачальники й останні ціни"), width=34),
            ),
        ),
    ),
)
