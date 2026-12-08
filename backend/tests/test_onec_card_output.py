"""Data of 1C for the technologist: product card (EAN, mass, brand, group, properties, discontinued), monthly output,
label check by 1C data, supplier prices and the money impact of a cost change, a dry-run package from a test base."""

import json
from datetime import date
from decimal import Decimal as D

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.analytics.explain import cost_explain
from apps.catalog.selectors import supplier_prices
from apps.integration_1c import props, services
from apps.integration_1c.models import ExchangeLog
from apps.recipes import labels
from apps.recipes.models import MonthlyOutput, Recipe
from apps.recipes.selectors import output_stats, output_window

from .factories import IngredientFactory, PriceFactory, RecipeFactory, VersionFactory

pytestmark = pytest.mark.django_db
TOKEN = "test-token-123"

PROPS = [
    {"name": "Срок годности, часы", "value": "168"},
    {"name": "Температура хранения", "value": "+2...+6"},
    {"name": "Нормативный документ", "value": "ДСТУ 4803:2013"},
    {"name": "Тип упаковки", "value": "картон"},
    {"name": "", "value": "пропущено"},
]


def product_row(**extra):
    row = {
        "guid": "g-cake", "name": "Торт Шоколадний з вишнею (1,1кг) ТМ", "kind": "PRODUCT", "unit": "шт",
        "ean": "4820000365482", "mass_kg": "1,1", "brand": "ОПТ торт", "group": "Власна ТМ",
        "group_path": "Готова продукція / Власна ТМ", "props": PROPS,
    }  # fmt: skip
    row.update(extra)
    return row


# ---- properties ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "hours"),
    [
        ({"Срок годности, часы": "168"}, 168),
        ({"Срок годности, дни": "50"}, 1200),
        ({"Срок годности, дни": "5", "Срок годности, часы": "72"}, 72),  # hours win
        ({"Термін придатності": "5 діб"}, 120),
        ({"Термін придатності": "72"}, 72),  # no unit, a large number: hours
        ({"Термін придатності": "3"}, 72),  # no unit, a small number: days
        ({"Срок хранения": "1 міс"}, 720),
        ({"Срок годности, часы": ""}, None),
        ({"Тип упаковки": "картон"}, None),
    ],
)
def test_shelf_life_from_properties(values, hours):
    assert props.shelf_life_hours(values) == hours


def test_properties_helpers():
    assert props.props_dict(PROPS) == {
        "Срок годности, часы": "168",
        "Температура хранения": "+2...+6",
        "Нормативный документ": "ДСТУ 4803:2013",
        "Тип упаковки": "картон",
    }
    assert props.props_dict({"a": "1", "b": None}) == {"a": "1"}
    assert props.props_dict("bad") == {}
    assert props.storage_text({"Температура хранения": "+6"}) == "за температури +6 °C"
    assert props.normative_doc({"Нормативный документ": "ДСТУ 4803:2013"}) == "ДСТУ 4803:2013"
    assert props.discontinued("Знято з виробництва / Торти")
    assert props.discontinued("Снято с производства")
    assert not props.discontinued("Готова продукція / ОМЕГА стм")


# ---- product card from the items section ----------------------------------------------------------------------


def test_product_card_comes_from_1c():
    cake = RecipeFactory(name="Торт Шоколадний з вишнею (1,1кг) ТМ", kind="PRODUCT", external_id="g-cake")
    entry = services.run_import({"format": "cakeerp-1c/1", "items": [product_row()]}, None)
    assert entry.status == "OK", entry.errors
    cake.refresh_from_db()
    assert cake.ean == "4820000365482" and cake.piece_mass_g == D("1100.000")
    assert (cake.brand, cake.group_1c, cake.normative_doc) == ("ОПТ торт", "Власна ТМ", "ДСТУ 4803:2013")
    assert cake.shelf_life_hours == 168 and cake.storage == "за температури +2...+6 °C"
    assert cake.onec_props["Тип упаковки"] == "картон"
    assert entry.stats["products"]["shelf_life"] == 1

    # the technologist's storage wording and a mass from the norms are kept
    cake.storage, cake.piece_mass_g = "у холодильнику", D("1050")
    cake.save()
    services.run_import({"format": "cakeerp-1c/1", "items": [product_row()]}, None)
    cake.refresh_from_db()
    assert cake.storage == "у холодильнику" and cake.piece_mass_g == D("1050")


def test_discontinued_product_is_hidden_and_comes_back():
    cake = RecipeFactory(name="Торт старий", kind="PRODUCT", external_id="g-old", status="ACTIVE")
    # outside «Готова продукція» the item comes as raw material: still the recipe card is updated
    row = {"guid": "g-old", "name": "Торт старий", "kind": "RAW", "unit": "шт", "group": "Торти",
           "group_path": "Знято з виробництва / Торти"}  # fmt: skip
    entry = services.run_import({"format": "cakeerp-1c/1", "items": [row]}, None)
    cake.refresh_from_db()
    assert cake.status == "DISCONTINUED" and entry.stats["products"]["discontinued"] == 1
    services.run_import({"format": "cakeerp-1c/1", "items": [{**row, "group_path": "Готова продукція / Торти"}]}, None)
    cake.refresh_from_db()
    assert cake.status == "ACTIVE"


def test_raw_material_shelf_life_from_properties():
    services.run_import(
        {"format": "cakeerp-1c/1", "items": [{"guid": "g-milk", "name": "Молоко", "unit": "кг",
                                             "props": [{"name": "Срок годности, дни", "value": "5"}]}]},
        None,
    )  # fmt: skip
    from apps.catalog.models import Ingredient

    assert Ingredient.objects.get(external_id="g-milk").shelf_life_days == 5


# ---- monthly output ------------------------------------------------------------------------------------------


def output_package():
    return {
        "format": "cakeerp-1c/1",
        "output": [
            {"product_guid": "g-cake", "month": "2026-09", "qty": "120", "unit": "шт"},
            {"product_guid": "g-cake", "month": "2026-08-01", "qty": 90, "unit": "шт"},
            {"product_guid": "g-cake", "month": "2026-07", "qty": 90, "unit": "шт"},
            {"product_guid": "g-cake", "month": "2026-06", "qty": 1000, "unit": "шт"},  # outside the window
            {"product_guid": "g-cream", "month": "2026-09", "qty": "30,5", "unit": "кг"},
            {"product_guid": "g-goods", "month": "2026-09", "qty": 5, "unit": "шт"},  # no recipe: goods for resale
            {"product_guid": "g-cake", "month": "2026-09", "qty": 1, "unit": "тонна"},
        ],
    }


def test_output_is_saved_overwritten_and_averaged():
    cake = RecipeFactory(kind="PRODUCT", external_id="g-cake", piece_mass_g=D("500"))
    cream = RecipeFactory(kind="SEMI", external_id="g-cream")
    entry = services.run_import(output_package(), None)
    assert entry.stats["output"] == {"created": 5, "no_recipe": 1, "errors": 1}
    assert "тонна" in entry.errors[0]
    again = services.run_import(output_package(), None)
    assert again.stats["output"]["unchanged"] == 5
    pkg = output_package()
    pkg["output"][0]["qty"] = 150
    assert services.run_import(pkg, None).stats["output"]["updated"] == 1

    today = date(2026, 10, 15)
    assert output_window(today) == [date(2026, 9, 1), date(2026, 8, 1), date(2026, 7, 1)]
    stats = output_stats(today=today)
    assert stats[cake.pk].qty == D("110.000") and stats[cake.pk].kg == D("55.000")  # (150+90+90)/3, × 0,5 кг
    assert stats[cream.pk].qty == D("10.167") and stats[cream.pk].unit == "kg"
    assert MonthlyOutput.objects.get(recipe=cake, month=date(2026, 9, 1)).kg == D("75")


def test_output_api_and_drafts_sorted_by_output(make_client):
    cake = RecipeFactory(name="А торт", kind="PRODUCT", external_id="g-cake", piece_mass_g=D("500"))
    other = RecipeFactory(name="Б тістечко", kind="PRODUCT")
    VersionFactory(recipe=cake, status="DRAFT")
    VersionFactory(recipe=other, status="DRAFT")
    services.run_import(output_package(), None)
    c = make_client("TECHNOLOGIST")
    data = c.get(f"/api/recipes/{cake.pk}/output/").json()
    assert data["unit"] == "pcs" and len(data["months"]) == 4 and data["months"][0]["month"] == "2026-09-01"
    rows = c.get("/api/recipe-versions/drafts/", {"sort": "output", "refresh": 1}).json()["results"]
    assert [r["name"] for r in rows][:2] == ["А торт", "Б тістечко"]
    assert rows[0]["output_unit"] == "pcs" and rows[1]["output_month"] is None


def test_cost_explain_gives_the_money_impact_per_month():
    flour = IngredientFactory(name="Борошно", unit="kg")
    PriceFactory(ingredient=flour, price=D("10"), date=date(2026, 9, 1))
    PriceFactory(ingredient=flour, price=D("20"), date=date(2026, 10, 1))
    cake = RecipeFactory(kind="PRODUCT", external_id="g-cake", piece_mass_g=D("1000"))
    v = VersionFactory(recipe=cake, status="APPROVED", yield_g=D("1000"))
    v.lines.create(type="RAW", ingredient=flour, qty=D("1000"), unit="g")
    MonthlyOutput.objects.create(recipe=cake, month=date(2026, 9, 1), qty=D("300"), unit="pcs")
    data = cost_explain(cake, date(2026, 9, 15), date(2026, 10, 15))
    assert data["delta"] == "10.00" and data["output_kg_month"] == "300.0" and data["impact_month"] == "3000.00"
    assert data["factors"][0]["effect_month"] == "3000.00"


# ---- labels by the data of 1C ---------------------------------------------------------------------------------


def test_label_check_by_1c_data(make_client):
    ok = RecipeFactory(name="Профітролі", kind="PRODUCT", external_id="g1", ean="4820000365703",
                       piece_mass_g=D("140"), shelf_life_hours=168)  # fmt: skip
    RecipeFactory(name="Двійник", kind="PRODUCT", external_id="g2", ean="4820000365703", piece_mass_g=D("140"))
    RecipeFactory(name="Кафе", kind="PRODUCT", external_id="g3")
    RecipeFactory(name="Битий", kind="PRODUCT", external_id="g4", ean="4820000365704")
    RecipeFactory(name="Знятий", kind="PRODUCT", external_id="g5", status="DISCONTINUED")
    RecipeFactory(name="Без 1С", kind="PRODUCT")
    rows = {r.name: r for r in labels.check_onec()}
    assert set(rows) == {"Профітролі", "Двійник", "Кафе", "Битий"}
    assert rows["Профітролі"].status == "error" and "Двійник" in rows["Профітролі"].findings[0]
    assert rows["Кафе"].status == "warn" and len(rows["Кафе"].findings) == 3
    assert rows["Битий"].status == "error"

    # with output from 1C only the products made in the last months are checked
    MonthlyOutput.objects.create(recipe=ok, month=date.today().replace(day=1), qty=D("10"), unit="pcs")
    assert [r.name for r in labels.check_onec()] == ["Профітролі"]
    res = make_client("VIEWER").get("/api/recipes/label-check-1c/")
    assert res.status_code == 200 and res.json()[0]["recipe_name"] == "Профітролі"


# ---- supplier prices -------------------------------------------------------------------------------------------


def test_supplier_prices(make_client):
    flour = IngredientFactory(name="Борошно", unit="kg")
    for on, sup, price in [
        (date(2026, 9, 1), "Млин", "20"),
        (date(2026, 10, 1), "Млин", "25"),
        (date(2026, 11, 1), "Агро", "24"),
        (date(2026, 11, 2), "", "30"),  # a price set in 1C without a supplier: not here
        (date(2024, 1, 1), "Старий", "5"),  # older than a year
    ]:
        PriceFactory(ingredient=flour, date=on, supplier=sup, price=D(price))
    rows = supplier_prices(flour.pk, today=date(2026, 12, 7))
    assert [r.supplier for r in rows] == ["Агро", "Млин"]
    mlyn = rows[1]
    assert (mlyn.count, mlyn.min_price, mlyn.max_price, mlyn.change_pct) == (2, D("20"), D("25"), D("25.0"))
    assert make_client("PRODUCTION").get(f"/api/ingredients/{flour.pk}/suppliers/").status_code == 403
    data = make_client("ECONOMIST").get(f"/api/ingredients/{flour.pk}/suppliers/").json()
    assert data[0]["supplier"] in ("Агро", "Млин")


# ---- a dry-run package from a test copy of the base ------------------------------------------------------------


@override_settings(ONEC_PUSH_TOKEN=TOKEN)
def test_dry_run_package_changes_nothing_and_can_repeat():
    RecipeFactory(name="Торт", kind="PRODUCT", external_id="g-cake")
    body = {"format": "cakeerp-1c/1", "package_id": "test-1", "base": "TEST_BASE_COPY", "dry_run": True,
            "items": [product_row()], "output": output_package()["output"]}  # fmt: skip
    c = APIClient()
    for _ in range(2):  # a check is never «already imported»
        res = c.post("/api/integration/1c/push/", json.dumps(body), content_type="application/json",
                     HTTP_AUTHORIZATION=f"Bearer {TOKEN}")  # fmt: skip
        assert res.status_code == 201 and res.json()["status"] == "DRY_RUN"
    assert ExchangeLog.objects.filter(status="DRY_RUN").count() == 2
    assert Recipe.objects.get(external_id="g-cake").ean == "" and not MonthlyOutput.objects.exists()
