"""Порівняння складу з файлу технолога з чинною версією рецептури в програмі — чисті функції без БД.

Рядок складу — (ключ, тип, назва, кількість, одиниця); ключ — («RAW», id сировини) або («SEMI», id НФ), тож
однакова позиція під іншою назвою у файлі — та сама. Кількості — у грамах або штуках, як у версіях рецептур.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

Key = tuple[str, int | None]


@dataclass(frozen=True)
class Item:
    key: Key
    type: str  # RAW | SEMI | PACK
    name: str
    qty: Decimal
    unit: str  # g | pcs


def diff_items(before: list[Item], after: list[Item]) -> list[dict[str, Any]]:
    """Зміни складу: added — лише у файлі, removed — лише в програмі, changed — інша норма. Однакові рядки
    не повертаються. Порядок — як у файлі, далі прибрані рядки в порядку програми. Повтор позиції сумується."""

    def merged(items: list[Item]) -> dict[Key, Item]:
        out: dict[Key, Item] = {}
        for it in items:
            prev = out.get(it.key)
            out[it.key] = it if prev is None else Item(it.key, it.type, prev.name, prev.qty + it.qty, it.unit)
        return out

    old, new = merged(before), merged(after)
    rows: list[dict[str, Any]] = []
    for key, it in new.items():
        was = old.get(key)
        if was is None:
            rows.append(_row(it, None, it.qty, "added"))
        elif was.qty.normalize() != it.qty.normalize() or was.unit != it.unit:
            rows.append(_row(it, was.qty, it.qty, "changed"))
    rows += [_row(it, it.qty, None, "removed") for key, it in old.items() if key not in new]
    return rows


def _row(it: Item, before: Decimal | None, after: Decimal | None, change: str) -> dict[str, Any]:
    return {"type": it.type, "name": it.name, "unit": it.unit, "before": before, "after": after, "change": change}
