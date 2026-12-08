"""Вивантаження списків проробок і актів списання в PDF і Excel (`?format=pdf|xlsx`)."""

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext_lazy as _l

from apps.core.export import Col, Meta, Part, Report, Section, Spec
from apps.recipes.calc import THOUSAND, q
from apps.recipes.models import LINE_UNITS

from .models import Scenario, WriteOff
from .pdf import UNITS

SCENARIOS = Spec(
    title=_l("Проробки"),
    filename="proroboky",
    filters={"search": _l("Пошук")},
    parts=(
        Part(
            cols=(
                Col("name", _l("Проробка"), width=34),
                Col("recipe_name", _l("Рецептура"), width=36),
                Col("status_title", _l("Статус"), width=12),
                Col("yield_g", _l("Вихід, г"), "num", width=10),
                Col("comment", _l("Коментар"), width=30),
                Col("updated_at", _l("Змінено"), "datetime", width=15),
            )
        ),
    ),
)

WRITEOFFS = Spec(
    title=_l("Акти списання на проробку"),
    filename="akty-spysannia",
    parts=(
        Part(
            cols=(
                Col("number", _l("Номер"), width=14),
                Col("date", _l("Дата"), "date", width=11),
                Col("recipe_name", _l("Рецептура"), width=36),
                Col("batch_g", _l("Замісу, г"), "num", width=10),
                Col("purpose", _l("Мета"), width=28),
                Col("status_title", _l("Статус"), width=12),
                Col("posted_at", _l("Проведено"), "datetime", width=15),
            )
        ),
    ),
)


SUMMARY = (
    ("yield_g", _l("Вихід, г")),
    ("material_cost", _l("Сировина, ₴")),
    ("packaging_cost", _l("Упаковка, ₴")),
    ("cost_per_kg", _l("Собівартість 1 кг, ₴")),
    ("kcal", _l("Енергетична цінність, ккал / 100 г")),
    ("protein", _l("Білки, г / 100 г")),
    ("fat", _l("Жири, г / 100 г")),
    ("carbs", _l("Вуглеводи, г / 100 г")),
    ("moisture_pct", _l("Вологість, %")),
    ("fat_on_dry_pct", _l("Жир на СР, %")),
    ("sugar_on_dry_pct", _l("Цукор на СР, %")),
)


def _scenario(data: Any) -> Meta:
    s = Scenario.objects.select_related("recipe").filter(pk=data.get("scenario")).first()
    return [(_l("Проробка"), s.name), (_l("Рецептура"), s.recipe.name)] if s else []


def _summary(data: Any) -> list[dict[str, Any]]:
    base, new = data.get("base") or {}, data.get("scenario_totals") or {}
    return [{"name": label, "before": base.get(k), "after": new.get(k)} for k, label in SUMMARY]


COMPARE = Spec(
    title=_l("Проробка: було / стало"),
    filename="proroboka-porivniannia",
    meta=lambda request, data: _scenario(data),
    parts=(
        Part(
            title=_l("Підсумки"),
            extract=_summary,
            cols=(
                Col("name", _l("Показник"), width=36),
                Col("before", _l("Чинна рецептура"), "num", width=14),
                Col("after", _l("Проробка"), "num", width=14),
            ),
        ),
        Part(
            title=_l("Склад"),
            path="lines",
            cols=(
                Col("name", _l("Складник"), width=36),
                Col("unit", _l("Одиниця"), choices=LINE_UNITS, width=9),
                Col("qty_before", _l("Було"), "num", width=11),
                Col("qty_after", _l("Стало"), "num", width=11),
                Col("cost_before", _l("Вартість була, ₴"), "money", width=12),
                Col("cost_after", _l("Вартість стала, ₴"), "money", width=12),
            ),
            warn=lambda r: bool(r.get("changed")),
        ),
        Part(
            title=_l("Інші постачальники"),
            path="suppliers",
            cols=(
                Col("name", _l("Сировина"), width=34),
                Col("supplier", _l("Постачальник"), width=26),
                Col("price_before", _l("Ціна була, ₴"), "money", width=12),
                Col("price_after", _l("Ціна стала, ₴"), "money", width=12),
                Col("change_pct", _l("Зміна, %"), "pct", width=9),
            ),
        ),
    ),
)


def act_report(doc: WriteOff, show_prices: bool) -> Report:
    """Акт списання на проробку в Excel: ті самі рядки, що в PDF (ціни — лише з правом view.prices)."""
    cols = [
        Col("no", "№", "int", 5),
        Col("name", "Сировина", width=40),
        Col("unit", "Од.", width=6),
        Col("qty", "Кількість", "num", 12),
    ]
    if show_prices:
        cols += [Col("price", "Ціна", "money", 11), Col("amount", "Сума, грн", "money", 12)]
    rows: list[dict[str, Any]] = []
    total = Decimal(0)
    for i, ln in enumerate(doc.lines.select_related("ingredient"), 1):
        row: dict[str, Any] = {"no": i, "name": ln.ingredient.name, "unit": UNITS.get(ln.unit, ln.unit), "qty": ln.qty}
        if show_prices:
            row |= {"price": ln.price, "amount": ln.amount}
            total += ln.amount or 0
        rows.append(row)
    if show_prices:
        rows.append({"name": "Разом", "amount": total})
    number = doc.number or "чернетка"
    meta: Meta = [
        ("Дата", f"{doc.date:%d.%m.%Y}"),
        ("Рецептура", doc.recipe.name),
        ("Заміс, кг", q(doc.batch_g / THOUSAND, 3) or ""),
    ]
    if doc.purpose:
        meta.append(("Мета", doc.purpose))
    return Report(
        f"Акт списання сировини на проробку № {number}",
        f"akt-spysannia-{doc.pk}",
        [Section(cols, rows, warn=lambda r: show_prices and "no" in r and r.get("price") is None)],
        meta,
        ["Технолог: ______________________  Комірник: ______________________"],
        language="uk",
    )
