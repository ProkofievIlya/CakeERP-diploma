"""Аналітичні звіти з SQLite (БД 2): динаміка цін сировини й планової собівартості рецептур.

Рядки вибираються ORM (параметризовані запити), агрегація — у Python на Decimal, бо SQLite рахує AVG у float.
Видалені ціни не враховуються; невідома собівартість (неповний розрахунок) лишається невідомою (None), а не нулем.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import Max, Min
from django.utils import timezone

from .models import PriceEvent, RecipeCostSnapshot

PLACES = Decimal("0.0001")


def _day(at: datetime) -> date:
    return timezone.localtime(at).date()


def _start(d: date) -> datetime:
    """Початок дня в часовому поясі програми: межі періоду як діапазон `at` (індекс), без перетворення кожного рядка."""
    return timezone.make_aware(datetime.combine(d, time.min))


def _change(first: Decimal, last: Decimal) -> Decimal:
    return abs(last / first - 1)


def _top[K, V](groups: dict[K, V], row: Callable[[K, V], dict[str, Any] | None], n: int) -> list[dict]:
    """Рядки звіту з найбільшою відносною зміною `first → last` (поля row мають `first_*`/`last_*`)."""
    out = [r for k, items in groups.items() if (r := row(k, items)) is not None]
    out.sort(key=lambda r: r["_change"], reverse=True)
    return [{k: v for k, v in r.items() if k != "_change"} for r in out[:n]]


def _group[K](items: Iterable[Any], key: Callable[[Any], K]) -> dict[K, list[Any]]:
    res: dict[K, list[Any]] = {}
    for it in items:
        res.setdefault(key(it), []).append(it)
    return res


def price_history(ingredient_id: int, since: date) -> list[dict[str, Any]]:
    """Середня, мінімальна й максимальна закупівельна ціна сировини за кожен день."""
    rows = PriceEvent.objects.filter(ingredient_id=ingredient_id, date__gte=since, deleted=False).order_by("date")
    by_day = _group(rows, lambda p: p.date)
    return [
        {
            "date": d,
            "price": (sum((p.price for p in ps), start=Decimal(0)) / len(ps)).quantize(PLACES),
            "min_price": min(p.price for p in ps),
            "max_price": max(p.price for p in ps),
        }
        for d, ps in by_day.items()
    ]


def cost_history(recipe_id: int, since: date) -> list[dict[str, Any]]:
    """Собівартість 1 кг рецептури за днями: останній знімок кожного дня."""
    snaps = RecipeCostSnapshot.objects.filter(recipe_id=recipe_id, at__gte=_start(since)).order_by("at", "id")
    last = {_day(s.at): s for s in snaps}  # later snapshots of the day overwrite earlier ones
    return [{"date": d, "cost_per_kg": s.cost_per_kg, "complete": int(s.complete)} for d, s in last.items()]


def price_changes(d_from: date, d_to: date, n: int = 20) -> list[dict[str, Any]]:
    """Перша й остання ціна кожної сировини в періоді; найбільші відносні зміни — першими."""
    rows = PriceEvent.objects.filter(deleted=False, date__range=(d_from, d_to)).order_by("date", "price_id")

    def row(ingredient_id: int, ps: list[PriceEvent]) -> dict[str, Any] | None:
        first, last = ps[0], ps[-1]
        if first.price <= 0 or first.price == last.price:
            return None
        return {
            "ingredient_id": ingredient_id,
            "ingredient": last.ingredient,
            "first_price": first.price,
            "last_price": last.price,
            "first_date": first.date,
            "last_date": last.date,
            "changes": len(ps),
            "_change": _change(first.price, last.price),
        }

    return _top(_group(rows, lambda p: p.ingredient_id), row, n)


def cost_changes(d_from: date, d_to: date, n: int = 20) -> list[dict[str, Any]]:
    """Собівартість 1 кг на початок періоду (останній знімок до нього включно, інакше перший у періоді) і на
    кінець; рецептури з невідомою або неповною собівартістю на будь-якому кінці не показуються.

    З бази читаються лише ці два знімки кожної рецептури (межі — агрегатами в SQL): з реальними даними з 1С знімків
    сотні тисяч, і читання всіх у Python не вкладалося в таймаут запиту.
    """
    upto = RecipeCostSnapshot.objects.filter(at__lt=_start(d_to + timedelta(days=1)))
    inside: dict[int, tuple[datetime, datetime]] = {
        rid: (first, last)
        for rid, first, last in upto.filter(at__gte=_start(d_from))
        .values("recipe_id")
        .annotate(first=Min("at"), last=Max("at"))
        .values_list("recipe_id", "first", "last")
    }
    before: dict[int, datetime] = dict(
        upto.filter(at__lt=_start(d_from + timedelta(days=1)))
        .values("recipe_id")
        .annotate(m=Max("at"))
        .values_list("recipe_id", "m")
    )
    times: set[datetime] = {t for rid, (first, last) in inside.items() for t in (before.get(rid, first), last)}
    at: dict[tuple[int, datetime], list[RecipeCostSnapshot]] = {}
    for s in RecipeCostSnapshot.objects.filter(at__in=times).order_by("at", "id"):
        if s.recipe_id in inside:
            at.setdefault((s.recipe_id, s.at), []).append(s)

    def row(recipe_id: int, bounds: tuple[datetime, datetime]) -> dict[str, Any] | None:
        b = before.get(recipe_id)
        # the same snapshot order as before: (at, id); the last one before the period, else the first inside it
        first = at[(recipe_id, b)][-1] if b is not None else at[(recipe_id, bounds[0])][0]
        last = at[(recipe_id, bounds[1])][-1]
        # an incomplete snapshot (some prices unknown) is a lower sum, not a cost: a price that arrives later would
        # look like a rise of thousands of percent (docs/calc-rules.md, «Динаміка цін і собівартості»)
        if not (first.complete and last.complete):
            return None
        if first.cost_per_kg is None or last.cost_per_kg is None or first.cost_per_kg <= 0:
            return None
        if first.cost_per_kg == last.cost_per_kg:
            return None
        return {
            "recipe_id": recipe_id,
            "recipe": last.recipe,
            "kind": last.kind,
            "first_cost": first.cost_per_kg,
            "last_cost": last.cost_per_kg,
            "complete": int(last.complete),
            "_change": _change(first.cost_per_kg, last.cost_per_kg),
        }

    return _top(inside, row, n)


def _stability_rows(rows: Iterable[PriceEvent]) -> dict[int, tuple[str, list[PriceEvent]]]:
    by_ing: dict[int, tuple[str, list[PriceEvent]]] = {}
    for p in rows:
        by_ing.setdefault(p.ingredient_id, (p.ingredient, []))[1].append(p)
    return by_ing


def supplier_stability(d_from: date, d_to: date) -> list[dict[str, Any]]:
    """Надійність постачальників за період (docs/calc-rules.md §24): скільки сировини й закупівель, середній
    коефіцієнт варіації цін (по сировині з ≥ 2 закупівлями), підвищення й зниження, середня зміна ціни.

    Один запит до SQLite (БД 2); спершу — найстабільніші, без оцінки — у кінці.
    """
    from apps.recipes.calc import price_stability, stability_level

    rows = (
        PriceEvent.objects.filter(deleted=False, date__range=(d_from, d_to))
        .exclude(supplier="")
        .order_by("supplier", "ingredient_id", "date", "price_id")
    )
    out: list[dict[str, Any]] = []
    for supplier, events in _group(rows, lambda p: p.supplier).items():
        stats = [price_stability([p.price for p in ps]) for _name, ps in _stability_rows(events).values()]
        cvs = [s.cv_pct for s in stats if s.cv_pct is not None]
        changes = [s.change_pct for s in stats if s.change_pct is not None and s.count >= 2]
        cv = sum(cvs, start=Decimal(0)) / len(cvs) if cvs else None
        out.append({
            "supplier": supplier,
            "ingredients": len(stats),
            "purchases": len(events),
            "last_date": max(p.date for p in events),
            "cv_pct": cv,
            "level": stability_level(cv),
            "rises": sum(s.rises for s in stats),
            "falls": sum(s.falls for s in stats),
            "avg_change_pct": sum(changes, start=Decimal(0)) / len(changes) if changes else None,
        })  # fmt: skip
    out.sort(key=lambda r: (r["cv_pct"] is None, r["cv_pct"] or 0, -r["purchases"]))
    return out


def supplier_history(supplier: str, d_from: date, d_to: date) -> list[dict[str, Any]]:
    """Історія закупівель постачальника за період: по кожній сировині — ціни за датами й стабільність."""
    from apps.recipes.calc import price_stability

    rows = PriceEvent.objects.filter(deleted=False, supplier=supplier, date__range=(d_from, d_to)).order_by(
        "ingredient_id", "date", "price_id"
    )
    out: list[dict[str, Any]] = []
    for ing_id, (name, ps) in _stability_rows(rows).items():
        s = price_stability([p.price for p in ps])
        out.append({
            "ingredient_id": ing_id,
            "ingredient": name,
            "count": s.count,
            "first_price": ps[0].price,
            "last_price": ps[-1].price,
            "last_date": ps[-1].date,
            "change_pct": s.change_pct,
            "cv_pct": s.cv_pct,
            "max_rise_pct": s.max_rise_pct,
            "rises": s.rises,
            "level": s.level,
            "history": [{"date": p.date, "price": p.price} for p in ps],
        })  # fmt: skip
    out.sort(key=lambda r: (-r["count"], r["ingredient"]))
    return out
