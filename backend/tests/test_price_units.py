"""Price units (docs/calc-rules.md §19): a price for a pack is flagged, kept out of the cost and recalculated."""

from datetime import date
from decimal import Decimal as D

import pytest
from django.test import override_settings

from apps.analytics.events import price_row
from apps.catalog.models import Ingredient, Price
from apps.catalog.services import check_units
from apps.integration_1c import services
from apps.recipes import calc

from .factories import IngredientFactory, PriceFactory

pytestmark = pytest.mark.django_db


def test_calc_typical_price_outlier_and_pack_price():
    assert calc.typical_price([D(10), D(11)]) is None  # fewer than 3 prices: unknown
    assert calc.typical_price([D(10), D(207), D(11), D(0)]) == D(11)  # median, zero is ignored
    assert calc.typical_price([D(10), D(11), D(12), D(200)]) == D("11.5")
    assert calc.unit_outlier(D("207.15"), D("10.82")) and calc.unit_outlier(D(2), D(10))
    assert not calc.unit_outlier(D(40), D(10)) and not calc.unit_outlier(D(10), None)
    assert not calc.unit_outlier(D(0), D(10))
    assert calc.pack_unit_price(D("207.15"), D(20)) == D("10.3575")
    with pytest.raises(ValueError):
        calc.pack_unit_price(D(1), D(0))


def napkins() -> Ingredient:
    ing = IngredientFactory(name="Серветка", unit="pcs")
    for day, price in ((1, "10.82"), (2, "10.90"), (3, "10.75"), (4, "207.15")):
        PriceFactory(ingredient=ing, date=date(2026, 12, day), price=D(price))
    return ing


def test_outlier_is_flagged_and_kept_out_of_the_cost_until_checked(make_client):
    ing = napkins()
    assert ing.price_on() == D("207.15")
    assert check_units([ing.pk]) == 1
    flagged = Price.objects.get(price=D("207.15"))
    assert (flagged.unit_check, flagged.typical_price, flagged.source_price) == ("OUTLIER", D("10.86"), D("207.15"))
    assert ing.price_on() == D("10.75")  # the previous checked price
    assert price_row(flagged)["deleted"] == 1  # out of the analytics too
    assert check_units([ing.pk]) == 0  # not flagged twice

    c = make_client("HEAD_TECHNOLOGIST")
    listed = c.get("/api/prices/?to_review=1").data["results"]
    assert [p["id"] for p in listed] == [flagged.pk] and listed[0]["ingredient_unit"] == "pcs"
    res = c.post(f"/api/prices/{flagged.pk}/resolve-unit/", {"pack_qty": "20"}, format="json")
    assert res.status_code == 200, res.data
    assert (D(res.data["price"]), D(res.data["source_price"]), res.data["unit_check"]) == (
        D("10.3575"),
        D("207.15"),
        "",
    )
    assert ing.price_on() == D("10.3575")
    flagged.refresh_from_db()
    assert flagged.unit_confirmed
    assert check_units([ing.pk]) == 0  # a checked price is never flagged again
    assert D(c.get("/api/ingredients/").data["results"][0]["current_price"]) == D("10.3575")


def test_a_price_can_be_confirmed_as_is_and_needs_the_price_permission(make_client):
    ing = napkins()
    check_units()
    flagged = Price.objects.get(unit_check="OUTLIER")
    assert make_client("TECHNOLOGIST").post(f"/api/prices/{flagged.pk}/resolve-unit/", {}).status_code == 403
    c = make_client("HEAD_TECHNOLOGIST")
    assert c.post(f"/api/prices/{flagged.pk}/resolve-unit/", {"pack_qty": "0"}, format="json").status_code == 400
    res = c.post(f"/api/prices/{flagged.pk}/resolve-unit/", {}, format="json")
    assert res.status_code == 200 and D(res.data["price"]) == D("207.15") and res.data["unit_confirmed"]
    assert ing.price_on() == D("207.15")


def package(prices):
    return {
        "items": [{"guid": "g-napkin", "name": "Серветка", "unit": "шт", "kind": "PACK"}],
        "prices": [{"item_guid": "g-napkin", "price_type": "Закупівельна", **p} for p in prices],
    }


@override_settings(ONEC_PRICE_TYPES="")
def test_exchange_keeps_the_unit_of_1c_and_does_not_overwrite_a_recalculated_price():
    rows = [{"date": f"2026-12-0{d}", "price": p, "unit": "шт"} for d, p in ((1, "10,82"), (2, "10,9"), (3, "10,75"))]
    rows.append({"date": "2026-12-04", "price": "207,15", "unit": "шт"})
    rows.append({"date": "2026-12-05", "price": "300", "unit": "кг"})  # another unit than the item's
    entry = services.run_import(package(rows), None)
    assert entry.stats["prices"]["created"] == 5 and entry.stats["prices"]["unit_check"] == 2
    by_date = {p.date.day: p for p in Price.objects.all()}
    assert (by_date[1].unit, by_date[1].unit_check) == ("шт", "")
    assert by_date[4].unit_check == "OUTLIER" and by_date[5].unit_check == "UNIT"
    from apps.catalog.services import resolve_unit

    resolve_unit(by_date[4].pk, None, pack_qty=D(20))
    again = services.run_import(package(rows), None)  # the hourly exchange sends the same prices again
    assert again.stats["prices"]["unchanged"] == 5
    by_date[4].refresh_from_db()
    assert by_date[4].price == D("10.3575") and by_date[4].unit_check == ""

    rows[3] = {"date": "2026-12-04", "price": "220", "unit": "шт"}  # the pack became dearer in 1C
    services.run_import(package(rows), None)
    by_date[4].refresh_from_db()
    assert (by_date[4].source_price, by_date[4].price, by_date[4].unit_check) == (D("220"), D("11"), "")
