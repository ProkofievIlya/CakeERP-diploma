"""Постачальники сировини: порівняння цін, вплив на собівартість у гривнях, стабільність цін (§22–§24)."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from apps.catalog.selectors import supplier_comparison
from apps.recipes.calc import (
    IngredientData,
    LineInput,
    RecipeInput,
    monthly_usage,
    price_stability,
    stability_level,
    supplier_effect,
)
from apps.recipes.models import MonthlyOutput, RecipeLine

from .factories import IngredientFactory, PriceFactory, RecipeFactory

TODAY = date.today()


class R:
    def __init__(self, ingredients, recipes):
        self.i = {x.id: x for x in ingredients}
        self.r = {x.id: x for x in recipes}

    def ingredient(self, id):
        return self.i.get(id)

    def recipe(self, id):
        return self.r.get(id)


# ---- pure functions -------------------------------------------------------------------------------------------------


def test_price_stability():
    s = price_stability([D(40), D(45), D(40), D(50)])
    # mean 43.75, σ = √((14.0625 + 1.5625 + 14.0625 + 39.0625) / 4) = √17.1875 ≈ 4.1458 → КВ ≈ 9.48 %
    assert s.mean == D("43.75") and s.count == 4
    assert round(s.cv_pct, 2) == D("9.48") and s.level == "MODERATE"
    assert (s.rises, s.falls) == (2, 1)
    assert s.max_rise_pct == 25  # 40 → 50
    assert s.change_pct == 25
    assert price_stability([D(10)]).level == "UNKNOWN" and price_stability([]).mean is None
    assert price_stability([D(10), D(10)]).cv_pct == 0


def test_stability_levels():
    assert [stability_level(x) for x in (None, D("4.9"), D(5), D("14.9"), D(15))] == [
        "UNKNOWN", "STABLE", "MODERATE", "MODERATE", "VOLATILE",
    ]  # fmt: skip


def test_supplier_effect_unknown_is_not_zero():
    assert supplier_effect(D("0.5"), D(50), D(42)) == D(-4)
    assert supplier_effect(None, D(50), D(42)) is None
    assert supplier_effect(D(1), None, D(42)) is None


def test_monthly_usage_expands_semis_and_skips_packaging():
    ings = [
        IngredientData(1, "Борошно", "kg", D(50), D(1000)),
        IngredientData(2, "Яйця", "pcs", D(5), D(50)),
        IngredientData(3, "Коробка", "pcs", D(5), None, kind="PACK"),
    ]
    semi = RecipeInput(10, "Тісто", D(1000), [LineInput("RAW", D(800), 1), LineInput("RAW", D(4), 2, unit="pcs")])
    cake = RecipeInput(20, "Торт", D(2000), [LineInput("SEMI", D(1000), semi_id=10), LineInput("PACK", D(1), 3)])
    usage = monthly_usage({20: D(100), 99: D(5)}, R(ings, [semi, cake]))
    # 100 kg of cake = 50 batches; a batch needs 1000 g of dough = 800 g flour and 4 eggs
    assert usage == {1: D(40), 2: D(200)}


# ---- API ------------------------------------------------------------------------------------------------------------


@pytest.fixture
def cake(db):
    flour = IngredientFactory(name="Борошно", unit="kg", unit_mass_g=D(1000))
    sugar = IngredientFactory(name="Цукор", unit="kg", unit_mass_g=D(1000))
    PriceFactory(ingredient=sugar, date=TODAY - timedelta(5), supplier="Агро", price=D(30))
    for days, sup, price in [
        (200, "Старий", "30"),  # older than 90 days: not compared
        (60, "Млин", "40"),
        (10, "Млин", "45"),  # raised the price
        (5, "Агро", "42"),
        (1, "", "50"),  # the price set in 1C: the cost uses it
    ]:
        PriceFactory(ingredient=flour, date=TODAY - timedelta(days), supplier=sup, price=D(price))
    dough = RecipeFactory(name="Тісто", kind="SEMI")
    v = dough.versions.create(no=1, status="APPROVED", yield_g=D(1000))
    RecipeLine.objects.create(version=v, pos=1, type="RAW", ingredient=flour, qty=D(1000))
    product = RecipeFactory(name="Торт", kind="PRODUCT")
    v = product.versions.create(no=1, status="APPROVED", yield_g=D(1000))
    RecipeLine.objects.create(version=v, pos=1, type="SEMI", semi=dough, qty=D(500))
    RecipeLine.objects.create(version=v, pos=2, type="RAW", ingredient=sugar, qty=D(500))
    last_month = (TODAY.replace(day=1) - timedelta(1)).replace(day=1)
    MonthlyOutput.objects.create(recipe=product, month=last_month, qty=D(300), unit="kg")
    return flour, product


def test_supplier_comparison(cake):
    flour, _ = cake
    row = next(r for r in supplier_comparison(TODAY) if r["ingredient"] == flour.pk)
    assert row["current_price"] == D(50)
    assert [s["supplier"] for s in row["suppliers"]] == ["Агро", "Млин", "Старий"]
    assert [s["fresh"] for s in row["suppliers"]] == [True, True, False]
    assert (row["best_supplier"], row["best_price"], row["best_diff_pct"]) == ("Агро", D(42), D(-16))
    assert row["usage_month"] == D(150)  # 0.5 kg per kg × 300 kg
    assert row["best_effect_month"] == D(-1200)
    assert row["rose"] == ["Млин"]
    mlyn = row["suppliers"][1]
    assert (mlyn["count"], mlyn["prev_price"], mlyn["rise_pct"]) == (2, D(40), D("12.5"))


def test_supplier_comparison_api(cake, make_client):
    url = "/api/ingredients/supplier-comparison/"
    assert make_client("PRODUCTION").get(url).status_code == 403
    c = make_client("TECHNOLOGIST")
    data = c.get(url).json()
    assert data["count"] == 2 and data["results"][0]["name"] == "Борошно"  # the largest saving first
    flour = data["results"][0]
    assert (flour["best_price"], flour["best_effect_month"], flour["best_diff_pct"]) == ("42.0000", "-1200.00", "-16.0")
    assert c.get(url + "?only=rose").json()["count"] == 1
    assert c.get(url + "?only=multi").json()["count"] == 1  # sugar has one supplier
    assert c.get(url + "?only=cheaper&search=цук").json()["count"] == 0
    assert len(c.get(url + "?page_size=1&page=2").json()["results"]) == 1


def test_supplier_impact_api(cake, make_client):
    flour, product = cake
    url = f"/api/ingredients/{flour.pk}/supplier-impact/"
    assert make_client("PRODUCTION").get(url).status_code == 403
    data = make_client("ECONOMIST").get(url).json()
    assert data["current_price"] == "50.0000" and data["usage_month"] == "150.000"
    totals = {t["supplier"]: t["month"] for t in data["totals"]}
    assert totals == {"Агро": "-1200.00", "Млин": "-750.00", "Старий": "-3000.00"}
    [p] = data["products"]
    assert (p["id"], p["qty"], p["cost_per_kg"], p["kg_month"]) == (product.pk, "0.5000", "40.00", "300.0")
    agro = next(e for e in p["effects"] if e["supplier"] == "Агро")
    assert agro == {"supplier": "Агро", "per_kg": "-4.00", "pct": "-10.0", "month": "-1200.00"}


@pytest.mark.django_db(databases=["default", "analytics"])
@pytest.mark.usefixtures("cake")
def test_supplier_stability_from_analytics_db(make_client):
    c = make_client("ECONOMIST")
    rows = {r["supplier"]: r for r in c.get("/api/analytics/suppliers/").json()}
    assert set(rows) == {"Агро", "Млин", "Старий"}
    mlyn = rows["Млин"]
    # 40 → 45: mean 42.5, σ 2.5 → КВ 5.9 %
    assert (mlyn["cv_pct"], mlyn["level"], mlyn["rises"], mlyn["avg_change_pct"]) == ("5.9", "MODERATE", 1, "12.5")
    assert rows["Агро"]["ingredients"] == 2 and rows["Агро"]["level"] == "UNKNOWN"  # one purchase of each
    hist = c.get("/api/analytics/supplier-history/?supplier=Млин").json()
    assert [(h["ingredient"], h["unit"], h["count"], len(h["history"])) for h in hist] == [("Борошно", "kg", 2, 2)]
    assert c.get("/api/analytics/supplier-history/").status_code == 400
    assert make_client("PRODUCTION").get("/api/analytics/suppliers/").status_code == 403


# ---- a trial with another supplier (§25) ------------------------------------------------------------------------


def test_trial_with_another_supplier(cake, make_client):
    flour, product = cake
    c = make_client("TECHNOLOGIST")
    assert make_client("PRODUCTION").post("/api/scenarios/", {"recipe": product.pk}).status_code == 403
    r = c.post(
        "/api/scenarios/", {"recipe": product.pk, "supplier_ingredient": flour.pk, "supplier": "Агро"}, format="json"
    )
    assert r.status_code == 201, r.content
    s = r.json()
    assert s["name"] == "Торт — Борошно від «Агро»"
    assert [(x["name"], x["supplier"], x["price"]) for x in s["suppliers"]] == [("Борошно", "Агро", "42.0000")]
    # flour is inside the dough (a semi-finished product): its price changes there too
    cmp = c.get(f"/api/scenarios/{s['id']}/compare/").json()
    assert (cmp["base"]["cost_per_kg"], cmp["scenario_totals"]["cost_per_kg"]) == ("40.00", "36.00")
    assert cmp["cost_change_pct"] == "-10.00"
    assert cmp["suppliers"][0] | {"price_date": None} == {
        "ingredient": flour.pk, "name": "Борошно", "unit": "kg", "supplier": "Агро", "price_before": "50.0000",
        "price_after": "42.0000", "price_date": None, "change_pct": "-16.0",
    }  # fmt: skip

    url = f"/api/scenarios/{s['id']}/supplier/"
    assert c.post(url, {"ingredient": flour.pk, "supplier": "Млин"}).json()["suppliers"][0]["price"] == "45.0000"
    bad = c.post(url, {"ingredient": flour.pk, "supplier": "Нема"})
    assert bad.status_code == 400 and "Нема" in str(bad.json())
    box = IngredientFactory(name="Коробка", unit="pcs", kind="PACK")
    PriceFactory(ingredient=box, date=TODAY, supplier="Агро", price=D(5))
    assert c.post(url, {"ingredient": box.pk, "supplier": "Агро"}).status_code == 400  # not in the trial
    assert c.post(url, {"ingredient": flour.pk, "supplier": ""}).json()["suppliers"] == []
    assert c.post("/api/scenarios/", {"recipe": product.pk, "supplier": "Агро"}).status_code == 400


def test_trial_supplier_options(cake, make_client):
    _flour, product = cake
    c = make_client("TECHNOLOGIST")
    s = c.post("/api/scenarios/", {"recipe": product.pk}).json()
    rows = c.get(f"/api/scenarios/{s['id']}/supplier-options/").json()
    # flour inside the dough and sugar straight in the cake, each with its suppliers
    assert [(r["name"], [x["supplier"] for x in r["suppliers"]]) for r in rows] == [
        ("Борошно", ["Агро", "Млин", "Старий"]),
        ("Цукор", ["Агро"]),
    ]


def test_supplier_comparison_file_has_whole_selection(cake, make_client):
    """Файл порівняння — уся вибірка без сторінок; постачальники з цінами в одній клітинці."""
    from io import BytesIO

    import openpyxl

    c = make_client("TECHNOLOGIST")
    res = c.get("/api/ingredients/supplier-comparison/?page_size=1&format=xlsx")
    rows = list(openpyxl.load_workbook(BytesIO(res.content)).active.iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if r[0] == "Сировина")
    assert [r[0] for r in rows[head + 1 :]] == ["Борошно", "Цукор"]
    assert "Агро — 42.0000" in rows[head + 1][10]
