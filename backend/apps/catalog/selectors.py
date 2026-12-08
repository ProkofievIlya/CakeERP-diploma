"""Читання довідника сировини без N+1: ціни закупівлі по постачальниках і їх порівняння."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from .models import Ingredient, Price

SUPPLIER_DAYS = 365
FRESH_DAYS = 90  # a supplier's price older than this is not compared (it may be gone)
RISE_DAYS = 30  # «raised the price» — the last purchase dearer than the one before, within these days


@dataclass
class SupplierPrices:
    """Ціни одного постачальника сировини за період (з прибуткових накладних 1С або внесені вручну)."""

    supplier: str
    count: int = 0
    first_date: date | None = None
    first_price: Decimal | None = None
    last_date: date | None = None
    last_price: Decimal | None = None
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    change_pct: Decimal | None = None
    history: list[tuple[date, Decimal]] = field(default_factory=list)


def supplier_prices(ingredient_id: int, today: date | None = None, days: int = SUPPLIER_DAYS) -> list[SupplierPrices]:
    """Ціни закупівлі сировини за `days` днів, згруповані за постачальником (одним запитом).

    Беруться ціни з постачальником (прибуткові накладні 1С, ручні); встановлені ціни 1С без постачальника — ні,
    ціни з неперевіреною одиницею (§19) — теж ні.
    Зміна, % — від першої до останньої ціни постачальника за період. Спершу постачальник з найсвіжішою ціною.
    """
    since = (today or date.today()) - timedelta(days=days)
    rows = (
        Price.objects.filter(ingredient_id=ingredient_id, date__gte=since, unit_check="")
        .exclude(supplier="")
        .order_by("date", "id")
        .values_list("supplier", "date", "price")
    )
    out: dict[str, SupplierPrices] = {}
    for supplier, on, price in rows:
        s = out.setdefault(supplier, SupplierPrices(supplier))
        s.count += 1
        if s.first_date is None:
            s.first_date, s.first_price = on, price
        s.last_date, s.last_price = on, price
        s.min_price = price if s.min_price is None else min(s.min_price, price)
        s.max_price = price if s.max_price is None else max(s.max_price, price)
        s.history.append((on, price))
    for s in out.values():
        if s.first_price and s.last_price is not None:
            s.change_pct = ((s.last_price - s.first_price) * 100 / s.first_price).quantize(Decimal("0.1"))
    return sorted(out.values(), key=lambda s: s.last_date or date.min, reverse=True)


def _latest_prices(ids: set[int], today: date) -> dict[int, Decimal]:
    """Ціна собівартості на сьогодні: остання дата, потім останній запис (правило Ingredient.price_on)."""
    latest: dict[int, Decimal] = {}
    rows = Price.objects.filter(ingredient_id__in=ids, unit_check="", date__lte=today).order_by(
        "ingredient_id", "-date", "-id"
    )
    for ing_id, price in rows.values_list("ingredient_id", "price"):
        latest.setdefault(ing_id, price)
    return latest


def supplier_comparison(today: date | None = None, days: int = SUPPLIER_DAYS) -> list[dict[str, Any]]:
    """Порівняння постачальників кожної сировини (docs/calc-rules.md §22): остання ціна кожного, найдешевший серед
    актуальних (закупівля не старша за FRESH_DAYS), різниця з ціною собівартості, хто підняв ціну за RISE_DAYS,
    потреба за місяць і скільки це в гривнях за місяць. Спершу — найбільша можлива економія.
    """
    from apps.recipes.calc import change_pct, supplier_effect
    from apps.recipes.selectors import ingredient_usage

    today = today or date.today()
    fresh_since, rise_since = today - timedelta(days=FRESH_DAYS), today - timedelta(days=RISE_DAYS)
    rows = (
        Price.objects.filter(date__gte=today - timedelta(days=days), date__lte=today, unit_check="")
        .exclude(supplier="")
        .order_by("ingredient_id", "date", "id")
        .values_list("ingredient_id", "supplier", "date", "price")
    )
    by_ing: dict[int, dict[str, dict[str, Any]]] = {}
    for ing_id, supplier, on, price in rows:
        s = by_ing.setdefault(ing_id, {}).setdefault(supplier, {"supplier": supplier, "count": 0, "prev_price": None})
        if s["count"]:
            s["prev_price"] = s["last_price"]
        s["count"] += 1
        s["last_price"], s["last_date"] = price, on
    if not by_ing:
        return []
    ids = set(by_ing)
    current = _latest_prices(ids, today)
    usage = ingredient_usage()
    items = {i.pk: i for i in Ingredient.objects.filter(pk__in=ids)}
    out = []
    for ing_id, sups in by_ing.items():
        item = items.get(ing_id)
        if item is None:
            continue
        cur = current.get(ing_id)
        suppliers = []
        for s in sups.values():
            rise = change_pct(s["prev_price"], s["last_price"])
            suppliers.append({
                **s,
                "fresh": s["last_date"] >= fresh_since,
                "rise_pct": rise,
                "rose": rise is not None and rise > 0 and s["last_date"] >= rise_since,
                "diff_pct": change_pct(cur, s["last_price"]),
            })  # fmt: skip
        suppliers.sort(key=lambda s: (not s["fresh"], s["last_price"], s["supplier"]))
        fresh = [s for s in suppliers if s["fresh"]]
        best = fresh[0] if fresh else None
        need = usage.get(ing_id)
        out.append({
            "ingredient": ing_id,
            "name": item.name,
            "unit": item.unit,
            "kind": item.kind,
            "current_price": cur,
            "suppliers": suppliers,
            "fresh_count": len(fresh),
            "best_supplier": best["supplier"] if best else None,
            "best_price": best["last_price"] if best else None,
            "best_diff_pct": change_pct(cur, best["last_price"]) if best else None,
            "usage_month": need,
            "best_effect_month": supplier_effect(need, cur, best["last_price"]) if best else None,
            "rose": [s["supplier"] for s in suppliers if s["rose"]],
        })  # fmt: skip
    out.sort(key=lambda r: (r["best_effect_month"] is None, r["best_effect_month"] or 0, r["name"]))
    return out
