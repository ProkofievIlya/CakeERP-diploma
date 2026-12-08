"""Stage 3: dry matter, moisture, fat and sugar on dry matter; costing and technological cards (PDF)."""

from decimal import Decimal as D

import pytest

from apps.recipes.calc import IngredientData, LineInput, RecipeInput, calc_recipe, solids_summary
from apps.recipes.models import RecipeLine

from .factories import IngredientFactory, PriceFactory, RecipeFactory

S = {"dry": D("100"), "sugar": D("100"), "fat": D("0")}  # sugar
FL = {"dry": D("86"), "sugar": D("0"), "fat": D("1")}  # flour
BU = {"dry": D("84"), "sugar": D("0"), "fat": D("82")}  # butter


class R:
    def __init__(self, ingredients, recipes):
        self.i = {x.id: x for x in ingredients}
        self.r = {x.id: x for x in recipes}

    def ingredient(self, id):
        return self.i.get(id)

    def recipe(self, id):
        return self.r.get(id)


ING = [
    IngredientData(1, "Цукор", "kg", D("40"), D("1000"), solids=S),
    IngredientData(2, "Борошно", "kg", D("30"), D("1000"), solids=FL),
    IngredientData(3, "Масло", "kg", D("300"), D("1000"), solids=BU),
    IngredientData(4, "Вода", "kg", D("0"), D("1000"), solids={"dry": D("0"), "sugar": D("0"), "fat": D("0")}),
    IngredientData(5, "Ваніль", "kg", D("900"), D("1000")),  # no dry matter
]
# 300 sugar + 500 flour + 200 butter + 100 water = 1100 g, baked to 1000 g (100 g of water lost)
DOUGH = RecipeInput(
    10,
    "Тісто",
    D("1000"),
    [
        LineInput("RAW", D("300"), ingredient_id=1),
        LineInput("RAW", D("500"), ingredient_id=2),
        LineInput("RAW", D("200"), ingredient_id=3),
        LineInput("RAW", D("100"), ingredient_id=4),
    ],
)
COOKIE = RecipeInput(20, "Печиво", D("500"), [LineInput("SEMI", D("500"), semi_id=10)])
BAD = RecipeInput(30, "З ваніллю", D("100"), [LineInput("RAW", D("100"), ingredient_id=5)])
REF = R(ING, [DOUGH, COOKIE, BAD])


def test_dry_matter_spreads_over_the_yield():
    c = calc_recipe(10, REF)
    # dry: 300 + 430 + 168 + 0 = 898 g per 1000 g; sugar 300; fat 5 + 164 = 169
    assert c.solids_complete and c.solids100 == {"dry": D("89.8"), "sugar": D("30"), "fat": D("16.9")}
    s = solids_summary(c.solids100)
    assert s.moisture_pct == D("10.2")
    assert round(s.fat_on_dry_pct, 4) == D("18.8196")  # Ж/СР = 16.9 × 100 / 89.8
    assert round(s.sugar_on_dry_pct, 4) == D("33.4076")


def test_semi_passes_its_solids_and_unknown_dry_matter_is_incomplete():
    assert calc_recipe(20, REF).solids100 == calc_recipe(10, REF).solids100
    assert calc_recipe(30, REF).solids_complete is False
    s = solids_summary({"dry": D("0"), "sugar": D("0"), "fat": D("0")})
    assert s.fat_on_dry_pct is None and s.sugar_on_dry_pct is None


@pytest.mark.django_db
def test_ingredient_solids_validation(make_client):
    c = make_client("TECHNOLOGIST")
    base = {"name": "Масло", "kind": "RAW", "unit": "kg"}
    assert c.post("/api/ingredients/", {**base, "dry_matter_pct": "120"}).status_code == 400
    r = c.post("/api/ingredients/", {**base, "dry_matter_pct": "50", "sugar_pct": "60"})
    assert r.status_code == 400 and "sugar_pct" in r.data
    r = c.post("/api/ingredients/", {**base, "dry_matter_pct": "50", "fat": "60"})
    assert r.status_code == 400 and "fat" in r.data
    r = c.post("/api/ingredients/", {**base, "dry_matter_pct": "84", "fat": "82", "composition": "вершки"})
    assert r.status_code == 201 and r.data["dry_matter_pct"] == "84.0000"


def _recipe():
    sugar = IngredientFactory(name="Цукор", dry_matter_pct=D("100"), sugar_pct=D("100"), fat=D("0"), protein=D("0"))
    box = IngredientFactory(name="Коробка", kind="PACK", unit="pcs")
    PriceFactory(ingredient=sugar, price=D("40"))
    rec = RecipeFactory(name="Помадка", kind="PRODUCT", code="ТК-15", storage="при 18 °C", shelf_life_hours=72)
    v = rec.versions.create(no=1, status="APPROVED", yield_g=D("900"), process="Змішати.\nЗварити.")
    RecipeLine.objects.create(version=v, type="RAW", ingredient=sugar, qty=D("1000"))
    RecipeLine.objects.create(version=v, type="PACK", ingredient=box, qty=D("1"), unit="pcs")
    return rec


@pytest.mark.django_db
def test_cost_endpoint_returns_solids(make_client):
    rec = _recipe()
    data = make_client("VIEWER").get(f"/api/recipes/{rec.pk}/cost/").data
    # 1000 g of sugar cannot give 900 g of product: the calculation says so
    assert data["solids"]["dry_pct"] == "111.11"
    assert any(i["code"] == "yield_lt_dry" for i in data["issues"])
    rec.versions.update(yield_g=D("1000"))
    data = make_client("VIEWER").get(f"/api/recipes/{rec.pk}/cost/").data
    assert data["solids"] == {
        "dry_pct": "100.00", "moisture_pct": "0.00", "fat_pct": "0.00", "sugar_pct": "100.00",
        "fat_on_dry_pct": "0.00", "sugar_on_dry_pct": "100.00",
    }  # fmt: skip


@pytest.mark.django_db
def test_pdf_cards_and_permissions(make_client):
    rec = _recipe()
    econ = make_client("ECONOMIST")
    res = econ.get(f"/api/recipes/{rec.pk}/costing-card/")
    assert res.status_code == 200 and res["Content-Type"] == "application/pdf"
    assert res.content.startswith(b"%PDF") and "kalkuliatsiia" in res["Content-Disposition"]
    tech = make_client("PRODUCTION")
    assert tech.get(f"/api/recipes/{rec.pk}/costing-card/").status_code == 403  # no prices for the floor
    res = tech.get(f"/api/recipes/{rec.pk}/tech-card/?version={rec.versions.get().pk}")
    assert res.status_code == 200 and res.content.startswith(b"%PDF")
    assert tech.get(f"/api/recipes/{rec.pk}/tech-card/?version=999999").status_code == 400
    empty = RecipeFactory(name="Без версій")
    assert econ.get(f"/api/recipes/{empty.pk}/tech-card/").status_code == 200  # incomplete, still printable


@pytest.mark.django_db
def test_costing_register(make_client):
    rec = _recipe()
    RecipeFactory(name="Лабораторний", scope="LAB", status="DEVELOPMENT")
    data = make_client("ECONOMIST").get("/api/recipes/costing/?search=Помад").data
    assert data["count"] == 1
    row = data["results"][0]
    assert row["id"] == rec.pk and row["version"] == 1 and row["cost_per_kg"] == "44.44" and row["basis"] == "kg"
    assert make_client("PRODUCTION").get("/api/recipes/costing/").status_code == 403
    assert make_client("HEAD_TECHNOLOGIST").get("/api/recipes/costing/").data["count"] == 1  # no Lab recipes


@pytest.mark.django_db
def test_costing_register_xlsx(make_client):
    """Реєстр у Excel: усі рядки за пошуком, числа — числами, лабораторних рецептур немає, без цін — 403."""
    from io import BytesIO

    import openpyxl

    rec = _recipe()
    RecipeFactory(name="Лабораторний", scope="LAB", status="DEVELOPMENT")
    res = make_client("ECONOMIST").get("/api/recipes/costing/?kind=&format=xlsx")
    assert res.status_code == 200 and "kalkuliatsii-" in res["Content-Disposition"]
    ws = openpyxl.load_workbook(BytesIO(res.content)).active
    rows = list(ws.iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if r[0] == "Найменування")
    assert len(rows) == head + 2
    data = rows[head + 1]
    assert data[0] == rec.name and data[2] == 1 and data[6] == 44.44 and data[8] == "кг"
    assert make_client("PRODUCTION").get("/api/recipes/costing/?format=xlsx").status_code == 403


@pytest.mark.django_db
def test_costing_register_queries_do_not_grow_with_rows(make_client, django_assert_max_num_queries):
    """Load test finding: the register loaded every semi and ingredient one by one (~13 queries per row)."""
    from django.core.management import call_command

    from apps.recipes.calc import calc_recipe as calc
    from apps.recipes.models import Recipe
    from apps.recipes.selectors import DbResolver

    call_command("seed_load", ingredients=30, semis=10, products=40)
    econ = make_client("ECONOMIST")
    with django_assert_max_num_queries(20):
        data = econ.get("/api/recipes/costing/?search=Н-виріб&page_size=40").data
    assert data["count"] == 40
    # the batch-loaded snapshot gives exactly the same numbers as lazy loading one recipe at a time
    first = Recipe.objects.get(pk=data["results"][0]["id"])
    lazy = calc(first.pk, DbResolver(), {})
    assert data["results"][0]["cost_per_kg"] == str(round(lazy.cost_per_kg, 2))
    assert all(row["complete"] for row in data["results"])
