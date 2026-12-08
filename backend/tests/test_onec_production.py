"""Дані виробництва з 1С на сайті: норма й факт витрат, брак з причинами, собівартість 1С проти планової,
залишки складників і замінники сировини (нічний обмін)."""

from decimal import Decimal as D

import pytest

from apps.catalog.models import IngredientAnalog
from apps.integration_1c import services
from apps.recipes.models import OnecCost, ProductDefect, ProductionFact

from .factories import IngredientFactory, priced_semi

pytestmark = pytest.mark.django_db


def _product():
    rec = priced_semi(price="100.00", kind="PRODUCT", name="Торт")  # 100 ₴/кг
    rec.external_id, rec.piece_mass_g = "g-cake", D("500")
    rec.save()
    flour = rec.versions.first().lines.first().ingredient
    flour.external_id = "g-flour"
    flour.save()
    return rec, flour


def _import(**sections):
    return services.run_import({"format": "cakeerp-1c/1", **sections}, None)


def test_import_production_sections():
    _rec, flour = _product()
    sugar = IngredientFactory(name="Цукор", external_id="g-sugar")
    entry = _import(
        facts=[
            {"product_guid": "g-cake", "month": "2026-11", "item_guid": "g-flour", "item_name": "Борошно",
             "unit": "кг", "qty": "105", "norm_qty": "100", "waste_qty": "1", "defect_qty": ""},
            {"product_guid": "g-x", "month": "2026-11", "item_guid": "g-flour", "qty": "1"},
        ],
        defects=[
            {"product_guid": "g-cake", "month": "2026-11", "source": "PRODUCTION", "reason": "Тріщини", "qty": "12"},
            {"product_guid": "g-cake", "month": "2026-11", "source": "WRITEOFF", "reason": "Термін", "qty": "3"},
            {"product_guid": "g-cake", "month": "2026-11", "source": "OTHER", "qty": "1"},
        ],
        onec_costs=[
            {"product_guid": "g-cake", "month": "2026-11", "unit": "шт", "qty": "200", "sum": "12000",
             "materials": "8000", "labour": "2000", "energy": "400", "variable": "10400", "fixed": "1600"},
            {"product_guid": "g-cake", "month": "2026-10", "unit": "шт", "qty": "0", "sum": "1"},
        ],
        stock=[{"item_guid": "g-flour", "qty": "250.5"}, {"item_guid": "g-cake", "qty": "1"}],
        analogs=[
            {"item_guid": "g-flour", "analog_guid": "g-sugar", "product_guid": "", "qty": "1", "analog_qty": "1.1",
             "priority": "1", "waste_pct": "2"},
            {"item_guid": "g-flour", "analog_guid": "g-none"},
        ],
    )  # fmt: skip
    assert entry.status == "PARTIAL" and len(entry.errors) == 1  # the unknown defect source
    st = entry.stats
    assert st["facts"] == {"created": 1, "no_recipe": 1} and st["onec_costs"] == {"created": 1, "no_output": 1}
    assert st["stock"] == {"updated": 1, "no_item": 1} and st["analogs"] == {"created": 1, "no_item": 1}
    f = ProductionFact.objects.get()
    assert f.ingredient == flour and f.qty == D("105") and f.norm_qty == D("100") and f.defect_qty is None
    assert ProductDefect.objects.count() == 2
    c = OnecCost.objects.get()
    assert (c.unit, c.unit_cost, c.materials, c.fixed) == ("pcs", D("60"), D("40"), D("8"))
    flour.refresh_from_db()
    assert flour.stock_qty == D("250.5") and flour.stock_at is not None
    assert IngredientAnalog.objects.get().analog == sugar
    again = _import(facts=[{"product_guid": "g-cake", "month": "2026-11", "item_guid": "g-flour", "qty": "105",
                            "item_name": "Борошно", "unit": "кг", "norm_qty": "100", "waste_qty": "1"}])  # fmt: skip
    assert again.stats["facts"] == {"unchanged": 1}


def test_card_endpoint_and_permissions(make_client):
    rec, _flour = _product()
    _import(
        facts=[{"product_guid": "g-cake", "month": "2026-11", "item_guid": "g-flour", "item_name": "Борошно",
                "unit": "кг", "qty": "107", "norm_qty": "100"}],
        defects=[{"product_guid": "g-cake", "month": "2026-11", "source": "PRODUCTION", "reason": "Тріщини",
                  "qty": "12"}],
        onec_costs=[{"product_guid": "g-cake", "month": "2026-11", "unit": "шт", "qty": "100", "sum": "5500"}],
    )  # fmt: skip
    data = make_client("ECONOMIST").get(f"/api/recipes/{rec.pk}/onec-production/").data
    line = data["facts"][0]["lines"][0]
    assert data["facts"][0]["month"] == "2026-11-01" and line["deviation_pct"] == "7.0" and line["flag"]
    assert data["defects"][0]["origin"] == "PRODUCTION" and data["defects"][0]["qty"] == "12.000"
    cost = data["costs"][0]
    assert cost["unit_cost"] == "55.00" and cost["planned_full_cost"] == "50.00" and cost["planned_diff_pct"] == "10.0"
    floor = make_client("PRODUCTION").get(f"/api/recipes/{rec.pk}/onec-production/").data
    assert floor["facts"] and floor["costs"][0]["unit_cost"] is None and floor["costs"][0]["planned_diff_pct"] is None


def test_ingredient_analogs_and_stock_are_read_only(make_client):
    _rec, flour = _product()
    sugar = IngredientFactory(name="Цукор", external_id="g-sugar", stock_qty=D("7"))
    IngredientAnalog.objects.create(ingredient=flour, analog=sugar, qty=D("1"), analog_qty=D("1.1"), priority=1)
    c = make_client("TECHNOLOGIST")
    rows = c.get(f"/api/ingredients/{flour.pk}/analogs/").data
    assert rows == [{
        "analog": sugar.pk, "name": "Цукор", "unit": "kg", "product_name": "", "qty": "1.000", "analog_qty": "1.100",
        "priority": 1, "waste_pct": None, "stock_qty": "7.000",
    }]  # fmt: skip
    c.patch(f"/api/ingredients/{flour.pk}/", {"stock_qty": "999"}, format="json")
    flour.refresh_from_db()
    assert flour.stock_qty is None
    assert str(IngredientAnalog.objects.get()) == f"{flour.pk} → {sugar.pk}"
