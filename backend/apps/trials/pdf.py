"""Акт списання сировини на проробку (PDF). Верстка — спільні помічники apps.recipes.pdf."""

from decimal import Decimal
from typing import Any

from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer

from apps.recipes.calc import THOUSAND, q
from apps.recipes.pdf import _approve_block, _build, _styles, _table

from .models import WriteOff

UNITS = {"kg": "кг", "g": "г", "l": "л", "ml": "мл", "pcs": "шт", "m": "м"}


def writeoff_act(doc: WriteOff, show_prices: bool) -> bytes:
    st = _styles()
    number = doc.number or "чернетка"
    story: list[Any] = [
        _approve_block(st),
        Spacer(1, 4 * mm),
        Paragraph(f"АКТ СПИСАННЯ СИРОВИНИ НА ПРОРОБКУ № {number}", st["title"]),
        Paragraph(
            f"від {doc.date:%d.%m.%Y} · рецептура: <b>{doc.recipe.name}</b> · заміс {q(doc.batch_g / THOUSAND, 3)} кг",
            st["base"],
        ),
    ]
    if doc.purpose:
        story.append(Paragraph(f"Мета: {doc.purpose}", st["base"]))
    story.append(Spacer(1, 3 * mm))
    head = ["№", "Сировина", "Од.", "Кількість"] + (["Ціна", "Сума, грн"] if show_prices else [])
    rows: list[list[Any]] = [head]
    total = Decimal(0)
    for i, ln in enumerate(doc.lines.select_related("ingredient"), 1):
        row: list[Any] = [i, Paragraph(ln.ingredient.name, st["base"]), UNITS.get(ln.unit, ln.unit), q(ln.qty, 3)]
        if show_prices:
            row += [q(ln.price, 2) or "немає ціни", q(ln.amount, 2) or "—"]
            total += ln.amount or 0
        rows.append(row)
    if show_prices:
        rows.append(["", "Разом", "", "", "", q(total, 2)])
    widths = [9.0, 95.0, 14.0, 25.0, 20.0, 22.0] if show_prices else [9.0, 120.0, 20.0, 30.0]
    story.append(_table(rows, widths, total_rows=1 if show_prices else 0))
    story += [
        Spacer(1, 10 * mm),
        Paragraph("Технолог: ______________________  Комірник: ______________________", st["base"]),
    ]
    return _build(story, f"Акт списання на проробку {number}")
