"""Задачі Celery, що заповнюють аналітичну базу SQLite (БД 2). Усі ідемпотентні: їх безпечно повторювати."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from celery import shared_task
from django.db import connections, transaction
from django.utils import timezone

from apps.core.cache import invalidate

from .routers import DB

BATCH = 5000
logger = logging.getLogger(__name__)
_catching_up = threading.Lock()
PRICE_FIELDS = ["date", "ingredient_id", "ingredient", "supplier", "price", "deleted", "version"]


def price_event(payload: dict[str, Any], version: int) -> dict[str, Any]:
    """Поля PriceEvent з події outbox (див. events.price_row); `version` — id події."""
    return {
        "date": date.fromisoformat(payload["date"]),
        "ingredient_id": payload["ingredient_id"],
        "ingredient": payload["ingredient"],
        "supplier": payload.get("supplier") or "",
        "price": Decimal(payload["price"]),
        "deleted": bool(payload["deleted"]),
        "version": version,
    }


def upsert_prices(events: dict[int, dict[str, Any]]) -> int:
    """Записує ціни (ключ — id ціни) у БД 2; рядок замінюється лише новішою версією. Повертає кількість змінених."""
    from .models import PriceEvent

    if not events:
        return 0
    with transaction.atomic(using=DB):
        current = dict(PriceEvent.objects.filter(price_id__in=events).values_list("price_id", "version"))
        fresh = [
            PriceEvent(price_id=pid, **row)
            for pid, row in events.items()
            if pid not in current or current[pid] < row["version"]
        ]
        PriceEvent.objects.bulk_create(
            fresh, update_conflicts=True, unique_fields=["price_id"], update_fields=PRICE_FIELDS
        )
    return len(fresh)


@shared_task
def flush_outbox() -> int:
    """Копіює ненадіслані події outbox у SQLite і позначає їх надісланими. Рядки блокуються з SKIP LOCKED, тож два
    воркери не беруть ту саму подію; невдалий запис лишає їх ненадісланими до наступного запуску."""
    from .models import Outbox

    with transaction.atomic():
        events = list(Outbox.objects.select_for_update(skip_locked=True).filter(sent_at__isnull=True)[:BATCH])
        if not events:
            return 0
        prices: dict[int, dict[str, Any]] = {}
        for e in events:  # ordered by id: the newest event of a price wins
            if e.stream == "prices":
                prices[e.payload["price_id"]] = price_event(e.payload, e.pk)
        upsert_prices(prices)
        Outbox.objects.filter(pk__in=[e.pk for e in events]).update(sent_at=timezone.now())
    return len(events)


@shared_task
def export_analytics() -> dict[str, int]:
    """Точка входу для Celery Beat (щохвилини)."""
    res = {"outbox": flush_outbox()}
    if any(res.values()):
        invalidate("analytics")  # new data in the analytics database: cached reports are stale
    return res


def snapshot_costs(at: datetime, on_date: date | None = None) -> int:
    """Записує планову собівартість 1 кг усіх виробничих рецептур на момент `at` (ціни — на дату `on_date`)."""
    from apps.recipes.calc import calc_recipe
    from apps.recipes.models import Recipe
    from apps.recipes.selectors import DbResolver

    from .models import RecipeCostSnapshot

    recipes = list(Recipe.objects.filter(scope="PRODUCTION").only("id", "name", "kind"))
    r = DbResolver(on_date=on_date)
    r.preload(rec.id for rec in recipes)  # a few queries for all recipes instead of ~13 per recipe
    memo: dict = {}
    rows = []
    for rec in recipes:
        c = calc_recipe(rec.id, r, memo)
        rows.append(
            RecipeCostSnapshot(
                at=at, recipe_id=rec.id, recipe=rec.name, kind=rec.kind, cost_per_kg=c.cost_per_kg, complete=c.complete
            )
        )
    RecipeCostSnapshot.objects.bulk_create(rows, batch_size=500)
    return len(rows)


@shared_task
def snapshot_recipe_costs() -> int:
    """Записує поточну планову собівартість усіх виробничих рецептур (історія для трендів; Celery Beat, щодня)."""
    n = snapshot_costs(timezone.now())
    if n:
        invalidate("analytics")
    return n


def catch_up() -> None:
    """Дотягує аналітику перед звітом: надсилає ненадіслані події й робить сьогоднішній знімок, якщо його ще немає.

    Потрібно там, де Celery Beat не працює (CELERY_EAGER=1); з воркером зазвичай нічого не робить.
    """
    from .models import Outbox, RecipeCostSnapshot

    changed = False
    while Outbox.objects.filter(sent_at__isnull=True).exists():
        if not flush_outbox():
            break  # the rest is locked by a worker that is sending it right now
        changed = True
    from .reports import _start

    # a range over the indexed `at`, not `at__date`: SQLite would convert every row of hundreds of thousands of
    # snapshots through a Python function (≈1 s per report on the server, twice per «Динаміка цін»)
    today = timezone.localdate()
    if not RecipeCostSnapshot.objects.filter(at__gte=_start(today), at__lt=_start(today + timedelta(days=1))).exists():
        changed = snapshot_costs(timezone.now()) > 0 or changed
    if changed:
        invalidate("analytics")


def catch_up_in_background() -> bool:
    """`catch_up` в окремому потоці, не чекаючи: звіт віддає те, що вже є в аналітиці.

    Для серверів без Celery (CELERY_EAGER=1): з реальними даними з 1С знімок собівартості всіх рецептур і тисячі
    подій outbox не вкладаються в таймаут запиту. Один такий потік на процес; повертає, чи його запущено.
    """
    if not _catching_up.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            catch_up()
        except Exception:  # the analytics database may be busy (rebuild): the next report tries again
            logger.exception("analytics catch-up failed")
        finally:
            connections.close_all()
            _catching_up.release()

    threading.Thread(target=run, name="analytics-catch-up", daemon=True).start()
    return True
