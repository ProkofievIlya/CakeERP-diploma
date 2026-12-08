"""Пояснення зміни собівартості рецептури за період: внесок зміни ціни кожної сировини й зміни складу.

Ціни на дату — з історії цін PostgreSQL (джерело істини); склад — чинна версія.
Залишок («інше») — те, що не пояснюють ціни сировини: ручна собівартість НФ, відсутні ціни, округлення.
Вплив у гривнях за місяць — зміна собівартості 1 кг × середній випуск за місяць з 1С (кг); без випуску — null.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from apps.recipes.calc import calc_recipe, change_pct, cost_factors, q
from apps.recipes.models import Recipe
from apps.recipes.selectors import DbResolver, output_stats


def cost_explain(recipe: Recipe, d_from: date, d_to: date) -> dict[str, Any]:
    """Собівартість 1 кг на початок і кінець періоду, внески цін сировини, залишок і затверджені версії."""
    before = DbResolver(on_date=d_from, include_lab=True)
    after = DbResolver(on_date=d_to, include_lab=True)
    c0, c1 = calc_recipe(recipe.id, before), calc_recipe(recipe.id, after)
    factors = cost_factors(recipe.id, before, after)
    delta = c1.cost_per_kg - c0.cost_per_kg if c0.cost_per_kg is not None and c1.cost_per_kg is not None else None
    explained = sum((f.effect for f in factors if f.effect is not None), start=Decimal(0))
    stat = output_stats([recipe.pk]).get(recipe.pk)
    kg_month = stat.kg if stat is not None else None

    def per_month(x: Decimal | None) -> str | None:
        return q(x * kg_month, 2) if x is not None and kg_month is not None else None

    versions = recipe.versions.filter(
        status__in=["APPROVED", "SUPERSEDED"], approved_at__date__gt=d_from, approved_at__date__lte=d_to
    ).order_by("approved_at")
    return {
        "recipe": recipe.pk,
        "name": recipe.name,
        "date_from": d_from,
        "date_to": d_to,
        "cost_from": q(c0.cost_per_kg, 2),
        "cost_to": q(c1.cost_per_kg, 2),
        "delta": q(delta, 2),
        "change_pct": q(change_pct(c0.cost_per_kg, c1.cost_per_kg), 2),
        "complete": c0.complete and c1.complete,
        "output_kg_month": q(kg_month, 1),
        "impact_month": per_month(delta),
        "factors": [
            {
                "ingredient": f.ingredient_id,
                "name": f.name,
                "qty": q(f.qty, 3),
                "unit": f.unit,
                "price_from": q(f.price_from, 2),
                "price_to": q(f.price_to, 2),
                "effect": q(f.effect, 2),
                "effect_month": per_month(f.effect),
                "share_pct": q(f.effect * 100 / delta, 1) if f.effect is not None and delta else None,
            }
            for f in factors
        ],
        "other": q(delta - explained, 2) if delta is not None else None,
        "versions": [{"no": v.no, "approved_at": v.approved_at} for v in versions],
    }
