"""Позначає вже завантажені ціни, що у 5 разів і більше відрізняються від звичайної ціни сировини
(docs/calc-rules.md §19), і передає їх в аналітику як вилучені, доки технолог їх не перевірить."""

from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.db import migrations

from apps.recipes.calc import typical_price, unit_outlier


def flag(apps: Any, schema_editor: Any) -> None:
    Price = apps.get_model("catalog", "Price")
    Outbox = apps.get_model("analytics", "Outbox")
    by_ing: dict[int, list[tuple[int, Decimal]]] = defaultdict(list)
    for ing_id, pk, price in Price.objects.filter(deleted_at__isnull=True).values_list("ingredient_id", "id", "price"):
        by_ing[ing_id].append((pk, price))
    flagged: list[Any] = []
    for rows in by_ing.values():
        typical = typical_price([price for _pk, price in rows])
        for pk, price in rows:
            if unit_outlier(price, typical):
                flagged.append((pk, typical))
    for pk, typical in flagged:
        p = Price.objects.select_related("ingredient").get(pk=pk)
        p.unit_check, p.typical_price, p.source_price = "OUTLIER", typical, p.price
        p.save(update_fields=["unit_check", "typical_price", "source_price"])
        Outbox.objects.create(stream="prices", payload={
            "price_id": p.pk, "date": p.date.isoformat(), "ingredient_id": p.ingredient_id,
            "ingredient": p.ingredient.name, "supplier": p.supplier, "price": str(p.price), "deleted": 1,
        })  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [("catalog", "0007_price_units"), ("analytics", "0002_price_events_and_cost_snapshots")]

    operations = [migrations.RunPython(flag, migrations.RunPython.noop)]
