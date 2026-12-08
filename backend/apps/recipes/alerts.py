"""Сповіщення про ріст планової собівартості виробів.

Після кожного завантаження цін (обмін з 1С, ручна перевірка) собівартість 1 кг усіх виробничих виробів
порівнюється з базою (`CostBaseline`) за правилом `calc.cost_watch`: ріст на поріг `COST_ALERT_PCT` і більше дає
одне зведене сповіщення ролям, які ведуть ціноутворення. Неповна собівартість (немає ціни) не порівнюється.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.rbac import MATRIX
from apps.core.services import notify

from .calc import RecipeCalc, calc_recipe, cost_watch, q
from .models import CostBaseline, Recipe
from .selectors import DbResolver

MAX_LISTED = 10


@dataclass
class CostRise:
    recipe_id: int
    name: str
    before: Decimal
    after: Decimal
    pct: Decimal


@transaction.atomic
def check_cost_rise(threshold_pct: Decimal | None = None) -> list[CostRise]:
    """Порівнює собівартість 1 кг виробів з базою, оновлює базу й сповіщає про ріст понад поріг.

    Повертає вироби, собівартість яких зросла на поріг і більше (за спаданням росту).
    """
    threshold = threshold_pct if threshold_pct is not None else settings.COST_ALERT_PCT
    recipes = list(Recipe.objects.filter(scope="PRODUCTION", kind="PRODUCT").only("id", "name"))
    bases = {b.recipe_id: b for b in CostBaseline.objects.select_for_update().filter(recipe__in=recipes)}
    r = DbResolver()  # one snapshot for all products
    r.preload(rec.id for rec in recipes)  # a few queries for all products instead of ~13 per product
    memo: dict[int, RecipeCalc] = {}  # shared cache of semi-finished products
    rises: list[CostRise] = []
    new: list[CostBaseline] = []
    changed: list[CostBaseline] = []
    for rec in recipes:
        c = calc_recipe(rec.id, r, memo)
        if not c.complete or c.cost_per_kg is None or c.cost_per_kg <= 0:
            continue
        base = bases.get(rec.id)
        value, rise = cost_watch(base.cost_per_kg if base else None, c.cost_per_kg, threshold)
        value = value.quantize(Decimal("0.0001"))
        if base is None:
            new.append(CostBaseline(recipe_id=rec.id, cost_per_kg=value))
        elif value != base.cost_per_kg:
            if rise is not None:
                rises.append(CostRise(rec.id, rec.name, base.cost_per_kg, c.cost_per_kg, rise))
            base.cost_per_kg = value
            changed.append(base)
    CostBaseline.objects.bulk_create(new)
    CostBaseline.objects.bulk_update(changed, ["cost_per_kg", "updated_at"])
    rises.sort(key=lambda x: x.pct, reverse=True)
    if rises:
        _notify(rises, threshold)
    return rises


def _n(x: Decimal, places: int = 2) -> str:
    return (q(x, places) or "").replace(".", ",")


def _notify(rises: list[CostRise], threshold: Decimal) -> None:
    # stored notifications are data: always in the main language
    lines = [f"• {x.name}: {_n(x.before)} → {_n(x.after)} ₴/кг (+{_n(x.pct, 1)} %)" for x in rises[:MAX_LISTED]]
    if len(rises) > MAX_LISTED:
        lines.append(f"… і ще {len(rises) - MAX_LISTED}")
    digest = hashlib.sha1(  # noqa: S324 - a dedup key, not security
        ",".join(f"{x.recipe_id}:{q(x.after)}" for x in rises).encode()
    ).hexdigest()[:12]
    notify(
        MATRIX["recipe.pricing"],
        f"cost-rise:{timezone.localdate():%Y%m%d}:{digest}",
        f"Собівартість зросла на {_n(threshold, 0)} % і більше: {len(rises)} вир.",
        "\n".join(lines),
        level="WARNING",
        link="/costing",
    )
