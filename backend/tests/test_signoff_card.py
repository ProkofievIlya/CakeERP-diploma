"""Costing card «for signature» (docs/calc-rules.md §21): per piece with prices, semi-product breakdowns per 1 kg."""

from decimal import Decimal as D

import pytest

from apps.recipes.calc import IngredientData, LineInput, RecipeInput, signoff_card
from apps.recipes.models import RecipeLine, TechCard
from apps.recipes.pdf import _norm

from .factories import IngredientFactory, PriceFactory, RecipeFactory
from .test_calc import REF, R


def rows(lines):
    return [(ln.type, ln.name, ln.unit, ln.qty, ln.price, ln.cost) for ln in lines]


def test_per_piece_with_prices_and_semi_breakdown():
    card = signoff_card(20, REF, pcs_per_batch=D(1))
    assert card.basis == "pcs" and card.complete
    assert rows(card.lines) == [
        ("SEMI", "Бісквіт", "kg", D("0.4"), D("90.000"), D("36.000")),
        ("SEMI", "Крем", "kg", D("0.3"), D("200"), D("60")),
        ("PACK", "Коробка", "pcs", D("1"), D("12.00"), D("12.00")),
    ]
    assert card.total == D("108.000")
    biscuit, cream = card.semis
    assert biscuit.name == "Бісквіт" and cream.name == "Крем" and cream.lines == []
    assert [(ln.name, ln.qty.quantize(D("0.0001")), ln.price, ln.cost) for ln in biscuit.lines] == [
        ("Яйця", D("0.6667"), None, None),
        ("Цукор", D("0.3333"), None, None),
        ("Борошно", D("0.3333"), None, None),
    ]
    assert biscuit.total_kg.quantize(D("0.0001")) == D("1.3333") and biscuit.yield_kg == D(1)


def test_piece_mass_and_per_kg_basis():
    half = signoff_card(20, REF, piece_mass_g=D("350"))
    assert half.basis == "pcs" and [ln.qty for ln in half.lines] == [D("0.2"), D("0.15"), D("0.5")]
    assert half.total == D("54.000")
    per_kg = signoff_card(20, REF)
    assert per_kg.basis == "kg" and per_kg.lines[0].qty.quantize(D("0.001")) == D("0.571")


def test_missing_price_marks_card_incomplete_not_zero():
    vanilla = IngredientData(5, "Ваніль", "kg", None, D("1000"))
    sugar = IngredientData(2, "Цукор", "kg", D("40"), D("1000"))
    rec = RecipeInput(30, "Помадка", D("1000"), [LineInput("RAW", D("900"), 2), LineInput("RAW", D("100"), 5)])
    card = signoff_card(30, R([vanilla, sugar], [rec]))
    assert not card.complete and card.total == D("36.000") and card.lines[1].cost is None
    nothing = signoff_card(30, R([vanilla], [RecipeInput(30, "X", D("1000"), [LineInput("RAW", D("100"), 5)])]))
    assert nothing.total is None and not nothing.complete


def test_nested_semi_listed_once_without_cycle():
    inner = RecipeInput(40, "Сироп", D("1000"), [LineInput("RAW", D("500"), 2)])
    outer = RecipeInput(41, "Крем", D("1000"), [LineInput("SEMI", D("100"), semi_id=40)])
    cake = RecipeInput(
        42, "Торт", D("500"), [LineInput("SEMI", D("200"), semi_id=41), LineInput("SEMI", D("50"), semi_id=40)]
    )
    sugar = IngredientData(2, "Цукор", "kg", D("40"), D("1000"))
    card = signoff_card(42, R([sugar], [inner, outer, cake]), pcs_per_batch=D(1))
    assert [s.name for s in card.semis] == ["Крем", "Сироп"]


@pytest.mark.parametrize(
    ("x", "text"),
    [(D("0.04"), "0,040"), (D("0.0017"), "0,0017"), (D("1"), "1,000"), (D("0.002128"), "0,002128")],
)
def test_norm_format(x, text):
    assert _norm(x) == text


@pytest.mark.django_db
def test_signoff_pdf_and_permissions(make_client):
    sugar = IngredientFactory(name="Цукор")
    box = IngredientFactory(name="Коробка & кришка", kind="PACK", unit="pcs")
    PriceFactory(ingredient=sugar, price=D("40"))
    syrup = RecipeFactory(name="Сироп №44", kind="SEMI")
    sv = syrup.versions.create(no=1, status="APPROVED", yield_g=D("1000"))
    RecipeLine.objects.create(version=sv, type="RAW", ingredient=sugar, qty=D("510"))
    rec = RecipeFactory(
        name="Торт Milk & Milk 600", kind="PRODUCT", ean="4820000000017", variant_label="Мережа А",
        piece_mass_g=D("600"), pcs_per_batch=D("1"),
    )  # fmt: skip
    v = rec.versions.create(no=1, status="APPROVED", yield_g=D("600"))
    RecipeLine.objects.create(version=v, type="SEMI", semi=syrup, qty=D("70"))
    RecipeLine.objects.create(version=v, type="PACK", ingredient=box, qty=D("1"), unit="pcs")
    TechCard.objects.create(recipe=rec, number="17")

    res = make_client("ECONOMIST").get(f"/api/recipes/{rec.pk}/signoff-card/?version={v.pk}")
    assert res.status_code == 200 and res["Content-Type"] == "application/pdf"
    assert res.content.startswith(b"%PDF") and "kalkuliatsiia-na-pidpys" in res["Content-Disposition"]
    assert make_client("PRODUCTION").get(f"/api/recipes/{rec.pk}/signoff-card/").status_code == 403
    empty = RecipeFactory(name="Без версій")
    assert make_client("ECONOMIST").get(f"/api/recipes/{empty.pk}/signoff-card/").status_code == 200
