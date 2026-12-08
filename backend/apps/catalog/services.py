"""Записи довідника сировини: перевірка одиниць закупівельних цін (docs/calc-rules.md §19)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal

from django.db import transaction
from django.utils.translation import gettext as _

from apps.core.audit import log
from apps.core.exceptions import DomainError
from apps.core.typing import Actor
from apps.recipes.calc import pack_unit_price, typical_price, unit_outlier

from .models import Price

Q4 = Decimal("0.0001")


def check_units(ingredient_ids: Iterable[int] | None = None) -> int:
    """Позначає ціни, що у 5 разів і більше відрізняються від звичайної ціни сировини (медіани перевірених цін).

    Ціни, які технолог уже перевірив (`unit_confirmed`), не позначаються. Позначена ціна не входить у
    собівартість, доки її не перевірять (`resolve_unit`). `None` — перевірити всю сировину. Повертає кількість
    нових позначок.
    """
    qs = Price.objects.all()
    if ingredient_ids is not None:
        ids = set(ingredient_ids)
        if not ids:
            return 0
        qs = qs.filter(ingredient_id__in=ids)
    by_ing: dict[int, list[tuple[int, Decimal, bool, str]]] = defaultdict(list)
    for row in qs.values_list("ingredient_id", "id", "price", "unit_confirmed", "unit_check"):
        by_ing[row[0]].append(row[1:])
    flagged = 0
    for rows in by_ing.values():
        typical = typical_price([price for _id, price, _ok, check in rows if not check])
        for pk, price, confirmed, check in rows:
            if check or confirmed or not unit_outlier(price, typical):
                continue
            p = Price.objects.select_related("ingredient").get(pk=pk)
            p.unit_check, p.typical_price = "OUTLIER", typical
            p.source_price = p.source_price if p.source_price is not None else p.price
            p.save(update_fields=["unit_check", "typical_price", "source_price", "updated_at"])  # outbox event
            flagged += 1
    return flagged


@transaction.atomic
def resolve_unit(price_id: int, user: Actor, *, pack_qty: Decimal | None = None) -> Price:
    """Технолог перевірив одиницю ціни: `pack_qty` — ціну задано за упаковку з N одиниць закупівлі
    (ціна = ціна в джерелі / N), без нього — ціна правильна. Ціна повертається в собівартість."""
    p = Price.objects.select_for_update().select_related("ingredient").get(pk=price_id)
    before = {
        "price": str(p.price), "unit_check": p.unit_check, "pack_qty": None if p.pack_qty is None else str(p.pack_qty),
    }  # fmt: skip
    source = p.source_price if p.source_price is not None else p.price
    if pack_qty is not None:
        if pack_qty <= 0:
            raise DomainError(_("Кількість в упаковці має бути більшою за нуль."), "pack_qty")
        p.price, p.pack_qty = pack_unit_price(source, pack_qty).quantize(Q4), pack_qty
    else:
        p.price, p.pack_qty = source, None
    p.source_price, p.unit_check, p.unit_confirmed = source, "", True
    p.save(update_fields=["price", "pack_qty", "source_price", "unit_check", "unit_confirmed", "updated_at"])
    after = {"price": str(p.price), "unit_check": "", "pack_qty": None if p.pack_qty is None else str(p.pack_qty)}
    log(user, p, "price_unit", before=before, after=after)
    return p
