"""Аналітичні події, що пишуться в outbox у тій самій транзакції, що й зміна ціни (див. models.Outbox).

Ціни передаються рядками (точні десяткові); видалена ціна й ціна з неперевіреною одиницею (§19) — та сама
подія з `deleted=1`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from .models import Outbox

if TYPE_CHECKING:
    from apps.catalog.models import Price


def _s(v: Decimal | None) -> str | None:
    return None if v is None else str(v)


def emit(stream: str, rows: list[dict[str, Any]]) -> None:
    Outbox.objects.bulk_create(Outbox(stream=stream, payload=row) for row in rows)


def price_row(price: Price) -> dict[str, Any]:
    return {
        "price_id": price.pk,
        "date": price.date.isoformat(),
        "ingredient_id": price.ingredient_id,
        "ingredient": price.ingredient.name,
        "supplier": price.supplier,
        "price": _s(price.price),
        # a later event with deleted=1 replaces the row; a price with an unchecked unit is out until it is checked
        "deleted": int(price.deleted_at is not None or bool(price.unit_check)),
    }
