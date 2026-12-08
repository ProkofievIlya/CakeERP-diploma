"""Будує аналітичну базу SQLite (БД 2) заново з PostgreSQL: ціни — з таблиці цін, історію собівартості — розрахунком
за історією цін на кожен день, коли ціни змінювалися (склад — чинні версії рецептур).

Запускається при старті контейнера з `--if-empty`: на порожньому томі (новий сервер) база
відновлюється сама. Повторний запуск безпечний: таблиці очищаються й заповнюються заново.
"""

from datetime import datetime, time, timedelta
from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.analytics.events import price_row
from apps.analytics.models import Outbox, PriceEvent, RecipeCostSnapshot
from apps.analytics.routers import DB
from apps.analytics.tasks import price_event, snapshot_costs, upsert_prices
from apps.catalog.models import Price
from apps.core.cache import invalidate


class Command(BaseCommand):
    help = "Будує аналітичну базу (SQLite) заново з даних PostgreSQL"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--if-empty", action="store_true", help="лише якщо в аналітичній базі ще немає цін")
        parser.add_argument("--days", type=int, default=90, help="за скільки днів відновити історію собівартості")

    def handle(self, *args: Any, **opts: Any) -> None:
        call_command("migrate", database=DB, interactive=False, verbosity=0)
        if opts["if_empty"] and PriceEvent.objects.exists():
            self.stdout.write("Аналітична база вже заповнена")
            return
        # events created after this point carry a bigger version and are applied on top by flush_outbox
        version = Outbox.objects.aggregate(v=Max("id"))["v"] or 0
        prices = Price.all_objects.select_related("ingredient")
        # short transactions: SQLite has one writer, and a rebuild of real data takes minutes on a small server;
        # one long transaction would make every report fail with «database is locked» until it ends
        with transaction.atomic(using=DB):
            PriceEvent.objects.all().delete()
            RecipeCostSnapshot.objects.all().delete()
            upsert_prices({p.pk: price_event(price_row(p), version) for p in prices})
        snaps = self._snapshots(opts["days"])
        invalidate("analytics")
        self.stdout.write(f"Ціни: {prices.count()}, знімки собівартості: {snaps}")
        self.stdout.write(self.style.SUCCESS("Аналітична база готова"))

    def _snapshots(self, days: int) -> int:
        """Знімок на початок періоду, на кожен день зміни цін і на сьогодні (між ними собівартість не змінювалась)."""
        today = timezone.localdate()
        start = today - timedelta(days=max(days, 1))
        changed = set(Price.all_objects.filter(date__gt=start, date__lt=today).values_list("date", flat=True))
        n = 0
        for d in sorted({start, *changed}):  # one transaction per day
            with transaction.atomic(using=DB):
                n += snapshot_costs(timezone.make_aware(datetime.combine(d, time(12))), on_date=d)
        with transaction.atomic(using=DB):
            return n + snapshot_costs(timezone.now())
