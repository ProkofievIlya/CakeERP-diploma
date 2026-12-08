"""Analytics: price events in the outbox, export to the SQLite analytics database, reports, rebuild from PostgreSQL."""

import os
from datetime import datetime, time, timedelta
from decimal import Decimal as D
from unittest import mock

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.analytics import reports, tasks
from apps.analytics.models import Outbox, PriceEvent, RecipeCostSnapshot
from apps.analytics.routers import AnalyticsRouter
from apps.catalog.models import Price
from apps.recipes.calc import change_pct

from .factories import IngredientFactory, priced_semi

pytestmark = pytest.mark.django_db(databases=["default", "analytics"])
TODAY = timezone.localdate()


@pytest.fixture
def flour():
    return IngredientFactory(name="Борошно", unit="kg")


def _at(d, hour=12):
    return timezone.make_aware(datetime.combine(d, time(hour)))


def _snap(recipe_id, d, cost, hour=12, complete=True):
    return RecipeCostSnapshot.objects.create(
        at=_at(d, hour),
        recipe_id=recipe_id,
        recipe=f"Рецептура {recipe_id}",
        kind="PRODUCT",
        cost_per_kg=None if cost is None else D(cost),
        complete=complete,
    )


def test_router_keeps_each_table_in_its_database():
    r = AnalyticsRouter()
    assert r.db_for_read(PriceEvent) == "analytics" and r.db_for_write(RecipeCostSnapshot) == "analytics"
    assert r.db_for_read(Outbox) is None and r.db_for_read(Price) is None
    assert r.allow_migrate("analytics", "analytics", "priceevent") and not r.allow_migrate(
        "default", "analytics", "priceevent"
    )
    assert r.allow_migrate("default", "analytics", "outbox") and not r.allow_migrate("analytics", "catalog", "price")
    assert r.allow_relation(Price(), Outbox()) is None


def test_price_changes_are_events(flour):
    p = Price.objects.create(ingredient=flour, date=TODAY, price=D("31.5"), supplier="Млин")
    p.soft_delete()
    events = [e.payload for e in Outbox.objects.filter(stream="prices")]
    assert [(e["price"], e["deleted"], e["supplier"]) for e in events] == [("31.5", 0, "Млин"), ("31.5", 1, "Млин")]


def test_flush_outbox_is_idempotent_and_retries_on_failure(flour):
    p = Price.objects.create(ingredient=flour, date=TODAY, price=D(30))
    Price.objects.create(ingredient=flour, date=TODAY, price=D(32))
    with (
        mock.patch("apps.analytics.tasks.upsert_prices", side_effect=ConnectionError("disk")),
        pytest.raises(ConnectionError),
    ):
        tasks.flush_outbox()
    assert Outbox.objects.filter(sent_at__isnull=True).count() == 2
    assert tasks.export_analytics() == {"outbox": 2}
    assert tasks.flush_outbox() == 0
    row = PriceEvent.objects.get(price_id=p.pk)
    assert (row.price, row.date, row.deleted, row.version) == (D(30), TODAY, False, Outbox.objects.first().pk)
    p.soft_delete()
    Outbox.objects.update(sent_at=None)  # everything is sent again: still one row per price, the newest version
    assert tasks.flush_outbox() == 3
    assert PriceEvent.objects.count() == 2 and PriceEvent.objects.get(price_id=p.pk).deleted


def test_older_event_never_replaces_newer(flour):
    p = Price.objects.create(ingredient=flour, date=TODAY, price=D(30))
    new = tasks.price_event({**Outbox.objects.get().payload, "price": "35"}, version=10)
    old = tasks.price_event(Outbox.objects.get().payload, version=5)
    assert tasks.upsert_prices({p.pk: new}) == 1
    assert tasks.upsert_prices({p.pk: old}) == 0
    assert PriceEvent.objects.get().price == D(35)
    assert tasks.upsert_prices({}) == 0


def test_change_pct():
    assert change_pct(D(40), D(50)) == D(25)
    assert change_pct(D(0), D(5)) is None and change_pct(None, D(5)) is None and change_pct(D(5), None) is None


def test_reports_on_real_rows(flour):
    sugar = IngredientFactory(name="Цукор", unit="kg")
    Price.objects.create(ingredient=flour, date=TODAY - timedelta(days=3), price=D(30))
    Price.objects.create(ingredient=flour, date=TODAY, price=D(36))
    Price.objects.create(ingredient=flour, date=TODAY, price=D(34))
    Price.objects.create(ingredient=flour, date=TODAY, price=D(99)).soft_delete()
    Price.objects.create(ingredient=sugar, date=TODAY - timedelta(days=2), price=D(20))
    Price.objects.create(ingredient=sugar, date=TODAY, price=D(21))
    tasks.flush_outbox()

    hist = reports.price_history(flour.pk, TODAY - timedelta(days=10))
    assert [(r["date"], r["price"], r["min_price"], r["max_price"]) for r in hist] == [
        (TODAY - timedelta(days=3), D(30), D(30), D(30)),
        (TODAY, D(35), D(34), D(36)),
    ]
    ch = reports.price_changes(TODAY - timedelta(days=10), TODAY)
    assert [(r["ingredient"], r["first_price"], r["last_price"], r["changes"]) for r in ch] == [
        ("Борошно", D(30), D(34), 3),  # +13 % comes before sugar's +5 %
        ("Цукор", D(20), D(21), 2),
    ]
    assert len(reports.price_changes(TODAY - timedelta(days=10), TODAY, n=1)) == 1


def test_cost_reports():
    _snap(1, TODAY - timedelta(days=40), "100")  # before the period: the starting value
    _snap(1, TODAY - timedelta(days=1), "110")
    _snap(1, TODAY, "120", hour=9)
    _snap(1, TODAY, "125", hour=15)  # the last snapshot of a day wins
    _snap(2, TODAY - timedelta(days=5), "50")
    _snap(2, TODAY, None, complete=False)  # unknown cost is never shown as a change
    _snap(3, TODAY - timedelta(days=5), "70")
    _snap(3, TODAY, "70")  # no change
    _snap(4, TODAY - timedelta(days=50), "10")  # nothing inside the period
    _snap(5, TODAY - timedelta(days=5), "5.36", complete=False)  # prices arrived later: not a +17 949 % rise
    _snap(5, TODAY, "966.65")
    _snap(6, TODAY - timedelta(days=5), "50")
    _snap(6, TODAY, "40", complete=False)  # a price went missing: not a fall

    hist = reports.cost_history(1, TODAY - timedelta(days=7))
    assert [(r["date"], r["cost_per_kg"]) for r in hist] == [(TODAY - timedelta(days=1), D(110)), (TODAY, D(125))]
    (c,) = reports.cost_changes(TODAY - timedelta(days=29), TODAY)
    assert (c["recipe_id"], c["first_cost"], c["last_cost"], c["complete"]) == (1, D(100), D(125), 1)


def test_changes_endpoint_and_catch_up(make_client, flour):
    tech = make_client("TECHNOLOGIST")
    Price.objects.create(ingredient=flour, date=TODAY - timedelta(days=5), price=D(30))
    Price.objects.create(ingredient=flour, date=TODAY, price=D(33))
    priced_semi(scope="PRODUCTION")
    # no Celery Beat (CELERY_EAGER=1): the report itself sends pending events and takes today's snapshot
    data = tech.get(f"/api/analytics/changes/?date_from={TODAY - timedelta(days=7)}&date_to={TODAY}").data
    (p,) = data["prices"]
    assert (p["ingredient"], p["first_price"], p["last_price"], p["change_pct"]) == (
        "Борошно",
        "30.0000",
        "33.0000",
        "10.0",
    )
    assert data["costs"] == [] and RecipeCostSnapshot.objects.count() == 1
    assert not Outbox.objects.filter(sent_at__isnull=True).exists()
    tech.get("/api/analytics/changes/")
    assert RecipeCostSnapshot.objects.count() == 1  # one catch-up snapshot per day


def test_report_errors_and_permissions(make_client):
    admin = make_client("ADMIN")
    with mock.patch("apps.analytics.reports.price_changes", side_effect=ConnectionError("disk")) as report:
        report.__name__ = "price_changes"
        res = admin.get("/api/analytics/changes/")
        assert res.status_code == 503 and "Аналітична база" in res.data["detail"]
    assert admin.get("/api/analytics/changes/?date_from=2026-12-10&date_to=2026-12-01").status_code == 400
    assert admin.get("/api/analytics/changes/?date_from=x").status_code == 400
    assert admin.get("/api/analytics/changes/?date_from=2020-01-01&date_to=2026-01-01").status_code == 400
    assert admin.get("/api/analytics/price-history/").status_code == 400
    assert make_client("PRODUCTION").get("/api/analytics/changes/").status_code == 403
    assert make_client("VIEWER").get("/api/analytics/price-history/?ingredient=1").status_code == 403
    PriceEvent.objects.create(price_id=1, date=TODAY, ingredient_id=1, ingredient="Борошно", price=D(30))
    hist = admin.get("/api/analytics/price-history/?ingredient=1&days=30").data
    assert hist == [{"date": TODAY.isoformat(), "price": "30.0000", "min_price": "30.0000", "max_price": "30.0000"}]
    assert admin.get("/api/analytics/cost-history/?recipe=1").data == []


def test_health_reports_both_databases(client):
    data = client.get("/api/health/").data
    assert data["postgres"] == "ok" and data["analytics"] == "ok"


def test_rebuild_restores_analytics_from_postgres(flour):
    priced_semi(scope="PRODUCTION")
    Price.objects.update(date=TODAY - timedelta(days=300))  # the factory price: long before the period
    Price.objects.create(ingredient=flour, date=TODAY - timedelta(days=10), price=D(30))
    Price.objects.create(ingredient=flour, date=TODAY - timedelta(days=200), price=D(20))
    Price.objects.create(ingredient=flour, date=TODAY, price=D(99)).soft_delete()
    out = open(os.devnull, "w")  # noqa: SIM115
    call_command("rebuild_analytics", "--days", "30", stdout=out)
    assert PriceEvent.objects.count() == 4 and PriceEvent.objects.filter(deleted=True).count() == 1
    # snapshots: start of the period, the day of the price change inside it, and now
    assert RecipeCostSnapshot.objects.count() == 3
    PriceEvent.objects.filter(deleted=False).delete()
    call_command("rebuild_analytics", "--if-empty", stdout=out)
    assert PriceEvent.objects.count() == 1  # not empty: left as is
    call_command("rebuild_analytics", stdout=out)
    assert PriceEvent.objects.count() == 4 and RecipeCostSnapshot.objects.count() > 0
    # events older than the rebuild never overwrite it; newer ones do
    assert tasks.flush_outbox() > 0 and PriceEvent.objects.count() == 4


def test_cost_snapshots_and_alerts_queries_do_not_grow_with_recipes(django_assert_max_num_queries):
    """Перебудова аналітики й сповіщення рахують усі рецептури: запити пакетні, не ~13 на рецептуру (деплой на Render
    не встигав стартувати з реальними даними з 1С)."""

    from apps.analytics.tasks import snapshot_costs
    from apps.recipes.alerts import check_cost_rise

    call_command("seed_load", ingredients=30, semis=10, products=40, users=1)
    with django_assert_max_num_queries(25):
        assert snapshot_costs(timezone.now()) == 50
    with django_assert_max_num_queries(25):
        check_cost_rise()


def test_reports_catch_up_in_background_on_servers_without_celery(make_client, settings):
    """Без воркера Celery: звіт не чекає дотягування аналітики (з реальними даними з 1С воно довше за таймаут запиту),
    і одночасно працює лише один такий потік."""
    import threading

    settings.ANALYTICS_BACKGROUND_CATCH_UP = True
    started, release = threading.Event(), threading.Event()

    def slow_catch_up():
        started.set()
        release.wait(5)

    tech = make_client("TECHNOLOGIST")
    with mock.patch("apps.analytics.tasks.catch_up", side_effect=slow_catch_up) as catch_up:
        assert tech.get("/api/analytics/changes/").status_code == 200  # answered while catch-up still runs
        assert started.wait(5)
        assert not tasks.catch_up_in_background()  # one at a time
        release.set()
        for _ in range(50):
            if tasks.catch_up_in_background():
                break
            threading.Event().wait(0.05)
        else:
            raise AssertionError("catch-up thread did not finish")
    assert catch_up.call_count == 2


def test_changes_report_in_excel_and_pdf(make_client, flour):
    """Звіт «Зміни цін і собівартості» — обидві таблиці у файлі, період підписано."""
    from io import BytesIO

    import openpyxl

    tech = make_client("TECHNOLOGIST")
    Price.objects.create(ingredient=flour, date=TODAY - timedelta(days=5), price=D(30))
    Price.objects.create(ingredient=flour, date=TODAY, price=D(33))
    url = f"/api/analytics/changes/?date_from={TODAY - timedelta(days=7)}&date_to={TODAY}"
    res = tech.get(url + "&format=xlsx")
    assert res.status_code == 200 and "zminy-" in res["Content-Disposition"]
    rows = list(openpyxl.load_workbook(BytesIO(res.content)).active.iter_rows(values_only=True))
    firsts = [r[0] for r in rows]
    assert "Зміни закупівельних цін" in firsts and "Зміни планової собівартості, за 1 кг" in firsts
    flour_row = rows[firsts.index("Борошно")]
    assert flour_row[3] == 30.0 and flour_row[5] == 33.0 and flour_row[6] == 10.0
    assert tech.get(url + "&format=pdf").content.startswith(b"%PDF")
    assert tech.get("/api/analytics/suppliers/?format=pdf").content.startswith(b"%PDF")
    bad = tech.get("/api/analytics/changes/?date_from=x&format=xlsx")
    assert bad.status_code == 400 and "date_from" in bad.json()


def test_catch_up_finds_todays_snapshot_by_local_day_boundaries():
    """Сьогоднішній знімок шукається діапазоном за індексом `at` у часовому поясі програми, а не `at__date`
    (на сотнях тисяч знімків SQLite перетворював кожен рядок): знімок о 00:30 за Києвом — уже «сьогодні»."""
    priced_semi(scope="PRODUCTION")  # without a today snapshot catch_up would take one for this recipe
    today = timezone.localdate()
    early = timezone.make_aware(datetime.combine(today, time(0, 30)))
    RecipeCostSnapshot.objects.create(at=early, recipe_id=1, recipe="Торт", kind="PRODUCT", cost_per_kg=D(1))
    RecipeCostSnapshot.objects.create(
        at=early - timedelta(hours=1), recipe_id=1, recipe="Торт", kind="PRODUCT", cost_per_kg=D(1)
    )
    tasks.catch_up()
    assert RecipeCostSnapshot.objects.count() == 2  # no second snapshot for today
