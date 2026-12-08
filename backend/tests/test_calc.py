"""Calc core tests, including the mandatory reference example (docs/calc-rules.md §10)."""

from decimal import Decimal as D

import pytest

from apps.recipes.calc import (
    IngredientData,
    LineInput,
    RecipeInput,
    calc_recipe,
    cost_watch,
    diameter_factor,
    expand_to_ingredients,
    find_cycle,
    pricing,
    q,
    resize_qty,
    scale_lines,
)


class R:
    def __init__(self, ingredients, recipes):
        self.i = {x.id: x for x in ingredients}
        self.r = {x.id: x for x in recipes}

    def ingredient(self, id):
        return self.i.get(id)

    def recipe(self, id):
        return self.r.get(id)


EGGS = IngredientData(1, "Яйця", "pcs", D("6.00"), D("60"), D("12"), allergens=["EGGS"])
SUGAR = IngredientData(2, "Цукор", "kg", D("40.00"), D("1000"))
FLOUR = IngredientData(3, "Борошно", "kg", D("30.00"), D("1000"), allergens=["GLUTEN"])
BOX = IngredientData(4, "Коробка", "pcs", D("12.00"), None, kind="PACK")

BISCUIT = RecipeInput(
    10,
    "Бісквіт",
    D("1500"),
    [
        LineInput("RAW", D("1000"), ingredient_id=1),
        LineInput("RAW", D("500"), ingredient_id=2),
        LineInput("RAW", D("500"), ingredient_id=3),
    ],
)
CREAM = RecipeInput(11, "Крем", D("1000"), [], manual_cost_per_kg=D("200"))
CAKE = RecipeInput(
    20,
    "Торт",
    D("700"),
    [
        LineInput("SEMI", D("400"), semi_id=10),
        LineInput("SEMI", D("300"), semi_id=11),
        LineInput("PACK", D("1"), ingredient_id=4),
    ],
)
REF = R([EGGS, SUGAR, FLOUR, BOX], [BISCUIT, CREAM, CAKE])


def test_reference_biscuit():
    c = calc_recipe(10, REF)
    assert c.sum_net_g == D("1880")
    assert q(c.cooking_loss_pct) == "20.21"
    assert q(c.material_cost) == "135.00"
    assert q(c.cost_per_kg) == "90.00"
    assert [q(l.cost) for l in c.lines] == ["100.00", "20.00", "15.00"]
    assert c.complete and c.allergens == ["EGGS", "GLUTEN"]


def test_unverified_allergens_are_not_none():
    """Невідомі алергени ≠ «немає»: сировина з неперевіреними алергенами (і в НФ) називається в розрахунку."""
    unchecked = IngredientData(5, "Цукор мішок 50 кг", "kg", D("40"), D("1000"), allergens_verified=False)
    box = IngredientData(6, "Коробка", "pcs", D("1"), None, kind="PACK", allergens_verified=False)
    semi = RecipeInput(30, "Сироп", D("100"), [LineInput("RAW", D("100"), ingredient_id=5)])
    cake = RecipeInput(
        31, "Торт", D("200"),
        [LineInput("SEMI", D("100"), semi_id=30), LineInput("RAW", D("100"), ingredient_id=3),
         LineInput("PACK", D("1"), ingredient_id=6)],
    )  # fmt: skip
    c = calc_recipe(31, R([unchecked, box, FLOUR], [semi, cake]))
    assert c.allergens == ["GLUTEN"]
    assert c.allergens_unverified == ["Цукор мішок 50 кг"]  # packaging does not count
    assert calc_recipe(10, REF).allergens_unverified == []


def test_reference_cake_pricing():
    c = calc_recipe(20, REF)
    assert q(c.material_cost) == "96.00"
    assert q(c.cost_per_kg) == "137.14"
    assert q(c.packaging_cost) == "12.00"
    assert c.approximate  # cream has a manual cost
    p = pricing(c, overhead_pct=D(15), markup_pct=D(60), pcs_per_batch=D(1), actual_price=D("199.00"))
    assert (q(p.overhead), q(p.full_cost), q(p.recommended_price)) == ("14.40", "122.40", "195.84")
    assert (q(p.margin_amount), q(p.margin_pct)) == ("76.60", "38.49")


def test_missing_price_is_not_zero():
    no_price = IngredientData(5, "Ваніль", "kg", None, D("1000"))
    rec = RecipeInput(30, "X", D("100"), [LineInput("RAW", D("100"), ingredient_id=5)])
    c = calc_recipe(30, R([no_price], [rec]))
    assert not c.complete and "1:price_missing" in c.issues


def test_nothing_priced_is_unknown_not_zero():
    """§20: no line has a cost → cost per kg and per piece are unknown (None), not 0,00."""
    no_price = IngredientData(5, "Ваніль", "kg", None, D("1000"))
    rec = RecipeInput(30, "X", D("100"), [LineInput("RAW", D("100"), ingredient_id=5)])
    c = calc_recipe(30, R([no_price], [rec]))
    assert c.cost_per_kg is None and c.cost_per_g is None
    assert pricing(c, pcs_per_batch=D(10)).full_cost is None
    assert pricing(c, piece_mass_g=D(50)).full_cost is None
    assert pricing(c).full_cost is None
    # one priced line of two: the partial cost stays visible, marked incomplete
    part = RecipeInput(31, "Y", D("200"), [*rec.lines, LineInput("RAW", D("100"), ingredient_id=2)])
    p = calc_recipe(31, R([no_price, SUGAR], [part]))
    assert q(p.cost_per_kg) == "20.00" and not p.complete
    # a parent of an unpriced semi-finished product: "semi_no_cost", also unknown
    parent = RecipeInput(32, "Z", D("100"), [LineInput("SEMI", D("100"), semi_id=30)])
    z = calc_recipe(32, R([no_price], [rec, parent]))
    assert z.cost_per_kg is None and "1:semi_no_cost" in z.issues


def test_parent_incomplete_through_nesting():
    no_price = IngredientData(5, "Ваніль", "kg", None, D("1000"))
    a = RecipeInput(1, "A", D("100"), [LineInput("RAW", D("100"), ingredient_id=5)])
    b = RecipeInput(2, "B", D("100"), [LineInput("SEMI", D("100"), semi_id=1)])
    c = RecipeInput(3, "C", D("100"), [LineInput("SEMI", D("100"), semi_id=2)])
    res = calc_recipe(3, R([no_price], [a, b, c]))
    assert not res.complete and "1:semi_incomplete" in res.issues


def test_zero_yield_and_unit_conversion():
    pcs_no_mass = IngredientData(6, "Штучне", "pcs", D("5"), None)
    rec = RecipeInput(40, "Y", D("0"), [LineInput("RAW", D("2"), ingredient_id=6, unit="pcs")])
    c = calc_recipe(40, R([pcs_no_mass], [rec]))
    assert "yield_invalid" in c.issues and "1:mass_unknown" in c.issues and not c.complete


def test_cycles_detected_not_raised():
    a = RecipeInput(1, "A", D("100"), [LineInput("SEMI", D("50"), semi_id=2)])
    b = RecipeInput(2, "B", D("100"), [LineInput("SEMI", D("50"), semi_id=3)])
    c = RecipeInput(3, "C", D("100"), [LineInput("SEMI", D("50"), semi_id=1)])
    r = R([], [a, b, c])
    assert any("cycle:" in i for i in calc_recipe(1, r).issues)
    assert find_cycle(3, 1, R([], [a, b, RecipeInput(3, "C", D("100"), [])])) == [3, 1, 2, 3]


def test_scale_and_requirements():
    c = calc_recipe(10, REF)
    half = scale_lines(c, D("0.5"))
    assert half[0]["gross_g"] == D("500") and q(half[0]["cost"]) == "50.00"
    need = expand_to_ingredients(20, REF, D(3))  # 3 cakes: 1200 g biscuit = 0.8 batch
    assert need[2]["gross_g"] == D("400") and need[1]["gross_g"] == D("800") and need[4]["pcs"] == D(3)


def test_nutrition_with_losses():
    sugar = IngredientData(
        2, "Цукор", "kg", D("40"), D("1000"), nutrition={"protein": D(0), "fat": D(0), "carbs": D(100), "fiber": D(0)}
    )
    rec = RecipeInput(50, "Сироп", D("500"), [LineInput("RAW", D("1000"), ingredient_id=2)])
    c = calc_recipe(50, R([sugar], [rec]))
    assert c.nutrition100["carbs"] == D(200) and c.nutrition100["kcal"] == D(800)


def test_diameter_factor_and_resize_qty():
    # 18 -> 16 cm at the same height: (16/18)^2 = 0.7901
    assert q(diameter_factor(D("18"), D("16")), 4) == "0.7901"
    # height 6 -> 4.5 cm as well: × 0.75
    assert q(diameter_factor(D("18"), D("16"), D("6"), D("4.5")), 4) == "0.5926"
    # one height alone is ignored, the same diameter keeps everything as is
    assert diameter_factor(D("20"), D("20"), D("6"), None) == D(1)
    with pytest.raises(ValueError):
        diameter_factor(D("0"), D("16"))
    with pytest.raises(ValueError):
        diameter_factor(D("18"), D("16"), D("0"), D("4"))
    k = D("0.5")
    assert resize_qty("RAW", D("400"), k) == D("200")
    assert resize_qty("SEMI", D("300"), k) == D("150")
    assert resize_qty("PACK", D("1"), k) == D("1")


def test_cost_watch():
    five = D("5")
    assert cost_watch(None, D("40"), five) == (D("40"), None)  # first value: the base, no alert
    assert cost_watch(D("40"), D("41.2"), five) == (D("40"), None)  # +3 %
    assert cost_watch(D("40"), D("42"), five) == (D("42"), D("5"))  # exactly the threshold: alert, new base
    assert cost_watch(D("40"), D("38"), five) == (D("38"), None)  # a fall lowers the base
