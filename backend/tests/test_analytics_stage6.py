"""Stage 6: why the cost per kg changed — the price effect of every raw material and the unexplained rest."""

from datetime import date, datetime
from decimal import Decimal as D

import pytest
from django.utils import timezone

from apps.recipes.calc import IngredientData, LineInput, RecipeInput, cost_factors, purchase_qty
from apps.recipes.models import RecipeLine

from .factories import IngredientFactory, PriceFactory, RecipeFactory


class R:
    def __init__(self, ingredients, recipes):
        self.i = {x.id: x for x in ingredients}
        self.r = {x.id: x for x in recipes}

    def ingredient(self, id):
        return self.i.get(id)

    def recipe(self, id):
        return self.r.get(id)


def _ings(flour, eggs):
    return [
        IngredientData(1, "Борошно", "kg", flour, D("1000")),
        IngredientData(2, "Яйця", "pcs", eggs, D("50")),
        IngredientData(3, "Коробка", "pcs", D("5"), None, kind="PACK"),
    ]


def test_purchase_qty_converts_grams_and_pieces():
    flour, eggs, _box = _ings(None, None)
    assert purchase_qty({"gross_g": D("1500"), "pcs": D("0")}, flour) == D("1.5")
    assert purchase_qty({"gross_g": D("100"), "pcs": D("3")}, eggs) == D("5")


def test_cost_factors_explain_price_changes_per_kg():
    semi = RecipeInput(10, "Тісто", D("500"), [LineInput("RAW", D("500"), 1), LineInput("RAW", D("4"), 2, unit="pcs")])
    cake = RecipeInput(20, "Торт", D("2000"), [LineInput("SEMI", D("1000"), semi_id=10), LineInput("PACK", D("1"), 3)])
    before = R(_ings(D("30"), D("5")), [semi, cake])
    after = R(_ings(D("40"), None), [semi, cake])
    f = cost_factors(20, before, after)
    # per 1 kg of cake: 0.5 kg flour (+10 ₴/kg → +5), 4 eggs with an unknown new price; packaging is not a factor
    assert [(x.name, x.qty, x.effect) for x in f] == [("Борошно", D("0.5"), D("5.0")), ("Яйця", D("4"), None)]


def test_cost_factors_of_unknown_recipe():
    assert cost_factors(1, R([], []), R([], [])) == []


@pytest.mark.django_db
def test_cost_explain_endpoint(make_client):
    flour = IngredientFactory(name="Борошно", unit="kg", unit_mass_g=D("1000"))
    sugar = IngredientFactory(name="Цукор", unit="kg", unit_mass_g=D("1000"))
    PriceFactory(ingredient=flour, date=date(2026, 11, 1), price=D("40"))
    PriceFactory(ingredient=flour, date=date(2026, 12, 1), price=D("50"))
    PriceFactory(ingredient=sugar, date=date(2026, 11, 1), price=D("30"))
    rec = RecipeFactory(name="Печиво", kind="PRODUCT")
    approved = timezone.make_aware(datetime(2026, 11, 20, 10, 0))
    v = rec.versions.create(no=2, status="APPROVED", yield_g=D("1000"), approved_at=approved)
    RecipeLine.objects.create(version=v, pos=1, type="RAW", ingredient=flour, qty=D("600"))
    RecipeLine.objects.create(version=v, pos=2, type="RAW", ingredient=sugar, qty=D("400"))

    url = f"/api/analytics/cost-explain/?recipe={rec.pk}&date_from=2026-11-15&date_to=2026-12-05"
    data = make_client("ECONOMIST").get(url).data
    assert (data["cost_from"], data["cost_to"], data["delta"], data["change_pct"]) == (
        "36.00",
        "42.00",
        "6.00",
        "16.67",
    )
    assert data["factors"][0] == {
        "ingredient": flour.pk, "name": "Борошно", "qty": "0.600", "unit": "kg", "price_from": "40.00",
        "price_to": "50.00", "effect": "6.00", "share_pct": "100.0", "effect_month": None,
    }  # fmt: skip
    assert data["factors"][1]["effect"] == "0.00"
    assert data["other"] == "0.00"
    assert [x["no"] for x in data["versions"]] == [2]

    c = make_client("PRODUCTION")
    assert c.get(url).status_code == 403
    admin = make_client()
    assert admin.get("/api/analytics/cost-explain/?recipe=x").status_code == 400
    assert admin.get("/api/analytics/cost-explain/?recipe=999999").status_code == 404
