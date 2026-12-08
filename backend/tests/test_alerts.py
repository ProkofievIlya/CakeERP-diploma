"""Notifications: planned cost growth over the threshold, exchange remarks, new drafts from 1C."""

from datetime import date
from decimal import Decimal as D
from unittest import mock

import pytest
from django.test import override_settings

from apps.core.exceptions import DomainError
from apps.core.models import Notification
from apps.integration_1c import services, tasks
from apps.recipes.alerts import check_cost_rise
from apps.recipes.models import CostBaseline, RecipeLine

from .factories import IngredientFactory, PriceFactory, RecipeFactory
from .test_exchange_stage2 import package

pytestmark = pytest.mark.django_db


def _cake():
    flour = PriceFactory(price=D("40.00"), date=date(2026, 11, 1), ingredient=IngredientFactory(unit="kg")).ingredient
    rec = RecipeFactory(name="Торт Трюфель", kind="PRODUCT")
    v = rec.versions.create(no=1, status="APPROVED", yield_g=D("1000"))
    RecipeLine.objects.create(version=v, pos=1, type="RAW", ingredient=flour, qty=D("1000"))
    return rec, flour


def _price(ing, value, day):
    PriceFactory(ingredient=ing, price=D(value), date=date(2026, 11, day))


def test_cost_rise_is_notified_once_and_accumulates():
    rec, flour = _cake()
    assert check_cost_rise(D("5")) == []  # first run only remembers the base
    assert CostBaseline.objects.get(recipe=rec).cost_per_kg == D("40.0000")
    assert not Notification.objects.exists()

    _price(flour, "41.20", 2)  # +3 %: below the threshold
    assert check_cost_rise(D("5")) == []
    _price(flour, "42.40", 3)  # +6 % from the base 40: the slow growth is noticed too
    [rise] = check_cost_rise(D("5"))
    assert (rise.before, rise.after, rise.pct) == (D("40.0000"), D("42.40"), D("6.00"))
    notes = Notification.objects.all()
    assert {n.role for n in notes} == {"ADMIN", "HEAD_TECHNOLOGIST", "ECONOMIST"}
    n = notes[0]
    assert n.level == "WARNING" and n.link == "/costing"
    assert n.title == "Собівартість зросла на 5 % і більше: 1 вир."
    assert "Торт Трюфель: 40,00 → 42,40 ₴/кг (+6,0 %)" in n.body
    # the same growth is not repeated; a fall lowers the base
    assert check_cost_rise(D("5")) == []
    _price(flour, "38.00", 4)
    check_cost_rise(D("5"))
    assert CostBaseline.objects.get(recipe=rec).cost_per_kg == D("38.0000")
    assert Notification.objects.count() == 3


def test_incomplete_cost_is_not_compared():
    rec = RecipeFactory(kind="PRODUCT")
    v = rec.versions.create(no=1, status="APPROVED", yield_g=D("1000"))
    RecipeLine.objects.create(version=v, pos=1, type="RAW", ingredient=IngredientFactory(unit="kg"), qty=D("500"))
    assert check_cost_rise(D("5")) == []
    assert not CostBaseline.objects.exists()


def test_exchange_notifies_remarks_once_a_day_and_new_drafts():
    data = package()
    entry = services.run_import(data, None)
    assert entry.errors
    remarks = Notification.objects.filter(key__startswith="exchange-errors:")
    assert {n.role for n in remarks} == {"ADMIN", "HEAD_TECHNOLOGIST", "ECONOMIST"}
    assert remarks[0].title.startswith("Обмін з 1С: зауважень — ") and remarks[0].link == "/integration"
    drafts = Notification.objects.filter(key__startswith="exchange-drafts:")
    assert {n.role for n in drafts} == {"ADMIN", "HEAD_TECHNOLOGIST", "TECHNOLOGIST"}
    assert drafts[0].title.startswith("З 1С прийшли нові нормативи: чернеток рецептур — ")
    assert drafts[0].link == "/integration/drafts"
    # the hourly exchange sends the same remarks again: no new notification today
    services.run_import(package(package_id="pkg-2"), None)
    assert Notification.objects.filter(key__startswith="exchange-errors:").count() == 3


def test_exchange_checks_cost_only_after_new_prices_and_not_on_dry_run():
    with mock.patch("apps.integration_1c.services.check_cost_rise") as check:
        services.run_import(package(), None, dry_run=True)
        assert not check.called and not Notification.objects.exists()
        services.run_import(package(), None)
        assert check.call_count == 1
        services.run_import({"format": "cakeerp-1c/1", "items": package()["items"]}, None)
        assert check.call_count == 1


@override_settings(ONEC_URL="https://1c.example/api")
def test_failed_pull_is_notified():
    failure = DomainError("1С недоступна: timeout")
    with mock.patch("apps.integration_1c.services.fetch", side_effect=failure), pytest.raises(DomainError):
        tasks.pull_from_1c()
    n = Notification.objects.get(role="ADMIN")
    assert n.level == "DANGER" and n.body == "1С недоступна: timeout"


def test_same_remark_is_one_line_with_a_count():
    from apps.integration_1c.models import ExchangeLog

    same = "«Контейнер ПЕТ»: невідома маса 1 шт напівфабрикату"
    entry = ExchangeLog.objects.create(
        direction="IMPORT",
        source="PUSH",
        status="PARTIAL",
        stats={"norms": {"errors": 4}},
        errors=[same] * 3 + ["інше"],
    )
    services.notify_exchange(entry)
    n = Notification.objects.filter(key__startswith="exchange-errors:").first()
    assert n is not None and n.title == "Обмін з 1С: зауважень — 4"
    assert n.body == f"• {same} (×3)\n• інше"
