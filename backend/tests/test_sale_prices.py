"""Ціни продажу з 1С і маржа (docs/calc-rules.md §28–§29): одиниця й ПДВ ціни, основний тип ціни, ризик
подорожчання сировини, маржа за місяць з випуском 1С, реєстр калькуляцій і вивантаження."""

from datetime import date
from decimal import Decimal as D
from io import BytesIO

import openpyxl
import pytest
from django.test import override_settings

from apps.integration_1c import services
from apps.recipes.calc import Pricing, margin, margin_risk, net_of_vat, to_basis
from apps.recipes.models import MonthlyOutput, Recipe, SalePrice

from .factories import priced_semi

pytestmark = pytest.mark.django_db


# ---- pure functions --------------------------------------------------------------------------------------------


def test_to_basis_converts_price_and_quantity():
    assert to_basis(D("200"), "kg", "pcs", D("500"), per_unit=True) == D("100")  # 200 ₴/кг → 100 ₴ за 500 г
    assert to_basis(D("100"), "pcs", "kg", D("500"), per_unit=True) == D("200")
    assert to_basis(D("10"), "kg", "pcs", D("500"), per_unit=False) == D("20")  # 10 кг = 20 шт
    assert to_basis(D("20"), "pcs", "kg", D("500"), per_unit=False) == D("10")
    assert to_basis(D("99"), "", "pcs", None, per_unit=True) == D("99")  # already per unit of the calculation
    assert to_basis(D("99"), "pcs", "pcs", None, per_unit=True) == D("99")
    assert to_basis(D("99"), "kg", "pcs", None, per_unit=True) is None  # unknown piece mass: unknown, not «as is»
    assert to_basis(None, "kg", "kg", None, per_unit=True) is None


def test_vat_and_margin():
    assert net_of_vat(D("120"), True, D("20")) == D("100")
    assert net_of_vat(D("120"), False, D("20")) == D("120")
    assert margin(D("122.40"), D("199")) == (D("76.60"), D("76.60") * 100 / D("199"))
    assert margin(None, D("199")) == (None, None)
    assert margin(D("10"), D("0")) == (None, None)


def _pricing(price="199", material="96", overhead="14.40", packaging="12"):
    full = D(material) + D(overhead) + D(packaging)
    m, m_pct = margin(full, D(price))
    return Pricing("pcs", D(material), D(overhead), D(packaging), full, None, D(price), m, m_pct)


def test_margin_risk_example_of_calc_rules():
    """Торт з §6: ціна 199, сировина 96, накладні 14,40, пакування 12 → маржа 76,60. +10 % сировини → +11,04."""
    r = margin_risk(_pricing(), D("10"), monthly_qty=D("300"))
    assert r.level == "OK" and r.extra_cost == D("11.04") and r.margin_after == D("65.56")
    assert r.breakeven_pct.quantize(D("0.1")) == D("69.4")  # 76.60 / 110.40 × 100
    assert r.monthly_margin == D("22980.00") and r.monthly_extra_cost == D("3312.00")
    with_pack = margin_risk(_pricing(), D("10"), include_pack=True)
    assert with_pack.extra_cost == D("12.24")


def test_margin_risk_levels():
    assert margin_risk(_pricing(price="130"), D("10")).level == "RISK"  # 7.60 margin, +11.04 → loss
    loss = margin_risk(_pricing(price="100"), D("10"))
    assert loss.level == "LOSS" and loss.breakeven_pct < 0
    unknown = Pricing("kg", None, None, None, None, None, D("100"), None, None)
    assert margin_risk(unknown, D("10")).level == "UNKNOWN"


# ---- import ----------------------------------------------------------------------------------------------------


def _product(guid="g-cake", **kw):
    rec = priced_semi(price="100.00", kind="PRODUCT", name=kw.pop("name", "Торт"), **kw)  # 100 ₴/кг
    rec.external_id, rec.piece_mass_g = guid, D("500")
    rec.save()
    return rec


def _row(price, price_type="Оптова", day="2026-12-01", unit="шт", vat=False, guid="g-cake"):
    return {"item_guid": guid, "date": day, "price_type": price_type, "price": price, "unit": unit, "vat_included": vat}


def _import(*rows):
    return services.run_import({"format": "cakeerp-1c/1", "sale_prices": list(rows)}, None)


def test_import_keeps_history_and_picks_the_main_type():
    rec = _product()
    entry = _import(
        _row("90", "Оптова"), _row("120", "Роздрібна", vat=True), _row("95", "Оптова", day="2026-12-05"),
        _row("10", guid="unknown"),
    )  # fmt: skip
    assert entry.status == "OK", entry.errors
    assert entry.stats["sale_prices"]["created"] == 3 and entry.stats["sale_prices"]["no_recipe"] == 1
    assert SalePrice.objects.filter(recipe=rec).count() == 3
    rec.refresh_from_db()
    # Оптова and Роздрібна both cover one product: the name decides; the latest price of the type wins
    assert (rec.actual_price, rec.actual_price_type, rec.actual_price_date, rec.actual_price_unit) == (
        D("95.0000"), "Оптова", date(2026, 12, 5), "pcs",
    )  # fmt: skip
    assert _import(_row("95", "Оптова", day="2026-12-05")).stats["sale_prices"]["unchanged"] == 1


@override_settings(ONEC_SALE_PRICE_TYPES="Роздрібна")
def test_configured_type_wins_and_vat_is_taken_out():
    rec = _product()
    _import(_row("90", "Оптова"), _row("120", "Роздрібна", vat=True))
    rec.refresh_from_db()
    assert rec.actual_price == D("100.0000") and rec.actual_price_type == "Роздрібна"  # 120 with 20 % VAT


def test_card_price_is_a_fallback_and_is_not_duplicated_daily():
    rec = _product()
    _import(_row("80", services.CARD_PRICE_TYPE, day="2026-12-01"))
    rec.refresh_from_db()
    assert rec.actual_price_type == services.CARD_PRICE_TYPE
    entry = _import(_row("80", services.CARD_PRICE_TYPE, day="2026-12-02"), _row("90", "Оптова"))
    assert entry.stats["sale_prices"]["unchanged"] == 1
    assert SalePrice.objects.filter(price_type=services.CARD_PRICE_TYPE).count() == 1
    rec.refresh_from_db()
    assert rec.actual_price_type == "Оптова"  # a price type of the register goes before the card price


def test_bad_rows_are_reported():
    _product()
    entry = _import(_row("-1"), _row("10", unit="ящик"), _row("10", price_type=""))
    assert entry.status == "PARTIAL" and len(entry.errors) == 3


# ---- API -------------------------------------------------------------------------------------------------------


def test_manual_price_drops_the_1c_type(make_client):
    rec = _product()
    _import(_row("90"))
    res = make_client("HEAD_TECHNOLOGIST").patch(f"/api/recipes/{rec.pk}/", {"actual_price": "70"}, format="json")
    assert res.status_code == 200, res.data
    rec.refresh_from_db()
    assert rec.actual_price == D("70") and rec.actual_price_type == "" and rec.actual_price_unit == ""


def test_cost_payload_lists_sale_prices(make_client):
    rec = _product()
    _import(_row("90"), _row("240", "Роздрібна", unit="кг", vat=True))
    c = make_client("ECONOMIST").get(f"/api/recipes/{rec.pk}/cost/").data
    assert c["pricing"]["basis"] == "pcs" and c["pricing"]["full_cost"] == "50.00"  # 100 ₴/кг × 500 г
    assert c["pricing"]["price_type"] == "Оптова" and c["pricing"]["margin_pct"] == "44.44"
    retail = next(r for r in c["sale_prices"] if r["price_type"] == "Роздрібна")
    assert retail["basis_price"] == "100.00" and retail["margin_amount"] == "50.00" and not retail["main"]
    assert make_client("PRODUCTION").get(f"/api/recipes/{rec.pk}/cost/").data["sale_prices"] == []


def test_margin_risk_endpoint_and_export(make_client):
    cheap = _product("g-1", name="Дешевий")
    _product("g-2", name="Дорогий")
    _import(_row("52", guid="g-1"), _row("90", guid="g-2"), _row("40", "Мережа", guid="g-2"))
    MonthlyOutput.objects.create(recipe=cheap, month=date(2026, 11, 1), qty=D("100"), unit="pcs")
    econ = make_client("ECONOMIST")
    rows = econ.get("/api/recipes/margin-risk/?raise_pct=10").data
    assert [r["name"] for r in rows] == ["Дешевий", "Дорогий"]
    first = rows[0]
    assert first["level"] == "RISK" and first["breakeven_pct"] == "4.0" and first["extra_cost"] == "5.00"
    assert first["monthly_qty"] == "100.0" and first["monthly_margin"] == "200"
    net = econ.get("/api/recipes/margin-risk/?price_type=Мережа").data
    assert [(r["name"], r["level"]) for r in net] == [("Дорогий", "LOSS")]
    assert [r["name"] for r in econ.get("/api/recipes/margin-risk/?level=OK").data] == ["Дорогий"]
    types = econ.get("/api/recipes/sale-price-types/").data
    assert types[0] == {"price_type": "Оптова", "products": 2, "main_for": 2}
    assert econ.get("/api/recipes/margin-risk/?raise_pct=-1").status_code == 400
    assert make_client("PRODUCTION").get("/api/recipes/margin-risk/").status_code == 403
    res = econ.get("/api/recipes/margin-risk/?raise_pct=10&format=xlsx")
    assert res.status_code == 200 and "marzha-podorozhchannia" in res["Content-Disposition"]
    sheet = list(openpyxl.load_workbook(BytesIO(res.content)).active.iter_rows(values_only=True))
    head = next(i for i, r in enumerate(sheet) if r[0] == "Виріб")
    assert sheet[head + 1][0] == "Дешевий" and sheet[head + 1][1] == "Стане збитковим"


def test_costing_register_has_price_type_and_breakeven(make_client):
    _product()
    _import(_row("90"))
    row = make_client("ECONOMIST").get("/api/recipes/costing/?kind=PRODUCT").data["results"][0]
    assert row["price_type"] == "Оптова" and row["breakeven_pct"] == "80.0"  # (90 − 50) / 50


def test_recipe_model_strings():
    rec = _product()
    sp = SalePrice.objects.create(recipe=rec, price_type="Оптова", date=date(2026, 12, 1), price=D("1"))
    assert "Оптова" in str(sp) and Recipe.objects.get(pk=rec.pk).actual_price is None


# ---- planned price of a new product in a trial (calc §30) ------------------------------------------------------


def test_price_for_margin_and_median():
    from apps.recipes.calc import median, price_for_margin

    assert price_for_margin(D("60"), D("40")) == D("100")
    assert price_for_margin(D("60"), D("100")) is None and price_for_margin(None, D("10")) is None
    assert median([D("3"), D("1"), D("2")]) == D("2") and median([D("1"), D("3")]) == D("2") and median([]) is None


def test_trial_planned_price_and_similar_products(make_client):
    rec = _product("g-new", name="Новий торт")  # 100 ₴/кг, piece 500 g
    rec.brand = "ОПТ торт"
    rec.save()
    for i, price in enumerate(("90", "110", "500"), 1):  # per piece of 500 g → 180, 220, 1000 ₴/кг
        other = _product(f"g-{i}", name=f"Торт {i}")
        other.brand = "ОПТ торт"
        other.save()
        _import(_row(price, guid=f"g-{i}"))
    c = make_client("HEAD_TECHNOLOGIST")
    sid = c.post("/api/scenarios/", {"recipe": rec.pk, "name": "Проба"}, format="json").data["id"]
    assert (
        c.patch(
            f"/api/scenarios/{sid}/", {"planned_price": "150", "target_margin_pct": "50"}, format="json"
        ).status_code
        == 200
    )
    p = c.get(f"/api/scenarios/{sid}/compare/").data["pricing"]
    assert p["full_cost_per_kg"] == "100.00" and p["margin_pct"] == "33.33" and p["price_for_target"] == "200.00"
    assert p["similar_price_per_kg"] == "220.00" and p["similar_count"] == 3 and p["similar_by"] == "brand"
    assert p["recipe_price_per_kg"] is None
