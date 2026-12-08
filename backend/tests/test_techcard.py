"""Tech card per the technologist's template, nutrition declaration on the label, TI process of all semis."""

from decimal import Decimal as D

import pytest

from apps.recipes import labels, techcard
from apps.recipes.calc import IngredientData, LineInput, RecipeInput, calc_recipe, tech_matrix
from apps.recipes.models import RecipeLine, TechCard

from .factories import IngredientFactory, PriceFactory, RecipeFactory


class R:
    def __init__(self, ingredients, recipes):
        self.i = {x.id: x for x in ingredients}
        self.r = {x.id: x for x in recipes}

    def ingredient(self, id):
        return self.i.get(id)

    def recipe(self, id):
        return self.r.get(id)


def _ing(id, name, dry, fat, sugar, sat=None, salt=None):
    decl = {"sat_fat": D(sat), "sugars": D(sugar), "salt": D(salt)} if sat is not None and salt is not None else None
    return IngredientData(
        id, name, "kg", D("10"), D("1000"),
        nutrition={"protein": D("0"), "fat": D(fat), "carbs": D("0")},
        solids={"dry": D(dry), "fat": D(fat), "sugar": D(sugar)},
        declaration=decl,
    )  # fmt: skip


FLOUR = _ing(1, "Борошно", "85.5", "1.1", "0", "0.2", "0")
SUGAR = _ing(2, "Цукор", "99.85", "0", "99.75", "0", "0")
BUTTER = _ing(3, "Масло", "84", "82.5", "0", "52", "0.1")
SALT = _ing(4, "Сіль", "99", "0", "0", "0", "100")
BOX = IngredientData(5, "Коробка", "pcs", D("1"), None, kind="PACK")
DOUGH = RecipeInput(10, "Тісто", D("1000"), [
    LineInput("RAW", D("600"), ingredient_id=1),
    LineInput("RAW", D("300"), ingredient_id=2),
    LineInput("RAW", D("200"), ingredient_id=3),
])  # fmt: skip
CREAM = RecipeInput(
    11, "Крем", D("500"), [LineInput("RAW", D("300"), ingredient_id=3), LineInput("RAW", D("200"), ingredient_id=2)]
)
CAKE = RecipeInput(20, "Торт", D("1400"), [
    LineInput("SEMI", D("1000"), semi_id=10),
    LineInput("SEMI", D("500"), semi_id=11),
    LineInput("RAW", D("5"), ingredient_id=4),
    LineInput("PACK", D("1"), ingredient_id=5),
])  # fmt: skip
REF = R([FLOUR, SUGAR, BUTTER, SALT, BOX], [DOUGH, CREAM, CAKE])


def test_tech_matrix_columns_per_semi_and_dry_matter():
    m = tech_matrix(20, REF)
    assert [c.title for c in m.columns] == ["Тісто", "Крем", "Сировина у виріб"]
    rows = {r.name: r for r in m.rows}
    assert [r.name for r in m.rows] == ["Борошно", "Цукор", "Масло", "Сіль"]  # recipe order, no packaging
    assert rows["Масло"].by_column == [D("200"), D("300"), D("0")]
    assert rows["Цукор"].total_g == D("500")
    assert m.column_totals == [D("1100"), D("500"), D("5")] and m.total_g == D("1605")
    # dry: 600 × 0.855 + 500 × 0.9985 + 500 × 0.84 + 5 × 0.99 = 513 + 499.25 + 420 + 4.95
    assert m.dry_g == D("1437.2")
    assert rows["Масло"].fat_g == D("412.5")
    assert round(m.fat_on_dry_pct, 2) == D("29.16")  # (6.6 + 412.5) × 100 / 1437.2
    assert round(m.sugar_on_dry_pct, 2) == D("34.70")
    assert m.yield_g == D("1400")


def test_tech_matrix_unknown_dry_matter_gives_no_ratio():
    flour = IngredientData(1, "Борошно", "kg", D("10"), D("1000"))
    rec = RecipeInput(1, "Хліб", D("500"), [LineInput("RAW", D("500"), ingredient_id=1)])
    m = tech_matrix(1, R([flour], [rec]))
    assert m.dry_g is None and m.fat_on_dry_pct is None and m.columns[0].semi_id is None


def test_declaration_spreads_over_yield_and_needs_all_raw_materials():
    c = calc_recipe(20, REF)
    assert c.declaration_complete
    # salt: 5 g + butter 500 × 0.001 = 5.5 g in 1400 g; saturated fat of butter: 500 × 0.52 + flour 600 × 0.002 = 261.2 g
    assert round(c.declaration100["salt"], 3) == D("0.393")
    assert round(c.declaration100["sat_fat"], 2) == D("18.66")
    no_salt = R([FLOUR, SUGAR, _ing(3, "Масло", "84", "82.5", "0"), SALT, BOX], [DOUGH, CREAM, CAKE])
    assert not calc_recipe(20, no_salt).declaration_complete


def test_nutrition_declaration_text_in_legal_order():
    text = labels.nutrition_declaration(calc_recipe(20, REF))
    assert text.startswith("Поживна цінність у 100 г продукту: енергетична цінність — ")
    order = ["кДж", "жири", "насичені жирні кислоти", "вуглеводи", "цукри", "білки", "сіль — 0,39 г"]
    assert [text.index(x) for x in order] == sorted(text.index(x) for x in order)
    partial = R([FLOUR, SUGAR, _ing(3, "Масло", "84", "82.5", "0"), SALT, BOX], [DOUGH, CREAM, CAKE])
    assert "сіль" not in labels.nutrition_declaration(calc_recipe(20, partial))


def test_num_uses_comma():
    assert techcard.num(D("8.3249"), 2) == "8,32" and techcard.num(None) == "—"


def _db_cake():
    flour = PriceFactory(
        price=D("30"), ingredient=IngredientFactory(
            name="Борошно", fat=D("1.1"), protein=D("10"), carbs=D("70"), dry_matter_pct=D("85.5"),
            sugar_pct=D("0"), sat_fat=D("0.2"), salt=D("0"),
        ),
    ).ingredient  # fmt: skip
    sugar = PriceFactory(
        price=D("40"), ingredient=IngredientFactory(
            name="Цукор", fat=D("0"), protein=D("0"), carbs=D("99.8"), dry_matter_pct=D("99.85"),
            sugar_pct=D("99.75"), sat_fat=D("0"), salt=D("0"),
        ),
    ).ingredient  # fmt: skip
    dough = RecipeFactory(name="Тісто пісочне", kind="SEMI")
    v = dough.versions.create(no=1, status="APPROVED", yield_g=D("900"), process="Замісити тісто.")
    RecipeLine.objects.create(version=v, pos=1, type="RAW", ingredient=flour, qty=D("600"))
    RecipeLine.objects.create(version=v, pos=2, type="RAW", ingredient=sugar, qty=D("300"))
    cake = RecipeFactory(name="Печиво", kind="PRODUCT", piece_mass_g=D("200"))
    v = cake.versions.create(no=1, status="APPROVED", yield_g=D("850"), process="Випікати 12 хв.")
    RecipeLine.objects.create(version=v, pos=1, type="SEMI", semi=dough, qty=D("900"))
    return cake


@pytest.mark.django_db
def test_tech_card_data_get_put_and_permissions(make_client):
    cake = _db_cake()
    url = f"/api/recipes/{cake.pk}/tech-card-data/"
    data = make_client("VIEWER").get(url).data
    assert [c["title"] for c in data["matrix"]["columns"]] == ["Тісто пісочне"]
    assert [x["key"] for x in data["organoleptic"]] == list(techcard.ORGANOLEPTIC)
    assert data["physchem"]["rows"][1]["tolerance"] == "±3"
    final = data["physchem"]["rows"][2]["values"]["final"]  # fat on dry, calculated
    assert "," in final
    assert len(data["toxic"]) == 4
    payload = {
        "number": "12",
        "organoleptic": {"shape": "кругла", "surface": "рівна"},
        "physchem": {"values": {"moisture": {"final": "6,0"}}, "tolerance": {"moisture": "±1"}, "extra": []},
        "micro": {"kmafanm": "1×10⁴"},
        "toxic": [],
        "mycotoxins": "",
    }
    assert make_client("VIEWER").put(url, payload, format="json").status_code == 403
    c = make_client("TECHNOLOGIST")
    res = c.put(url, payload, format="json")
    assert res.status_code == 200, res.data
    tc = TechCard.objects.get(recipe=cake)
    assert tc.number == "12" and tc.organoleptic["shape"] == "кругла"
    data = c.get(url).data
    assert data["number"] == "12"
    assert data["physchem"]["rows"][0]["values"]["final"] == "6,0" and data["physchem"]["rows"][0]["tolerance"] == "±1"
    assert len(data["toxic"]) == 4  # empty list = default elements
    pdf = c.get(f"/api/recipes/{cake.pk}/tech-card/")
    assert pdf.status_code == 200 and pdf["Content-Type"] == "application/pdf"


@pytest.mark.django_db
def test_instruction_process_lists_semis_first(make_client):
    cake = _db_cake()
    data = make_client("TECHNOLOGIST").get(f"/api/recipes/{cake.pk}/instruction/").data
    process = {s["key"]: s for s in data["sections"]}["process"]["text"]
    assert process.index("Напівфабрикат «Тісто пісочне»") < process.index("Виріб «Печиво»")
    assert "Замісити тісто." in process and "Випікати 12 хв." in process


def test_physchem_blank_when_yield_below_dry_matter():
    small = RecipeInput(30, "Малий вихід", D("400"), [LineInput("RAW", D("500"), ingredient_id=2)])
    c = calc_recipe(30, R([SUGAR], [small]))
    assert techcard._physchem_auto(c) == {"moisture": "", "sugar": "", "fat": ""}
