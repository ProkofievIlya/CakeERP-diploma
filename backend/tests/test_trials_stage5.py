"""Stage 5: what-if trials, write-off acts for trials, working recipes for the line, technological instructions."""

from decimal import Decimal as D

import pytest

from apps.core.exceptions import DomainError
from apps.recipes.calc import LineInput, RecipeInput, production_plan
from apps.recipes.models import RecipeLine
from apps.trials import services
from apps.trials.models import Scenario, WriteOff

from .factories import IngredientFactory, PriceFactory, RecipeFactory


class R:
    def __init__(self, recipes, ingredients=()):
        self.r = {x.id: x for x in recipes}
        self.i = {x.id: x for x in ingredients}

    def recipe(self, id):
        return self.r.get(id)

    def ingredient(self, id):
        return self.i.get(id)


def test_production_plan_collects_semi_needs_in_topological_order():
    cream = RecipeInput(3, "Крем", D("1000"), [LineInput("RAW", D("1000"), 1)])
    sponge = RecipeInput(
        2, "Бісквіт", D("500"), [LineInput("RAW", D("400"), 2), LineInput("SEMI", D("100"), semi_id=3)]
    )
    cake = RecipeInput(
        1, "Торт", D("1000"), [LineInput("SEMI", D("600"), semi_id=2), LineInput("SEMI", D("400"), semi_id=3)]
    )
    plan = production_plan(1, R([cake, sponge, cream]), D("2000"))
    assert [s.name for s in plan] == ["Торт", "Бісквіт", "Крем"]
    # cake ×2: sponge 1200 g (k = 2.4), cream 800 g directly + 100 × 2.4 = 240 g inside the sponge
    assert plan[1].need_g == D("1200") and plan[1].k == D("2.4")
    assert plan[2].need_g == D("1040")
    assert plan[1].lines[0].qty == D("960.0")


def test_production_plan_skips_cycles():
    a = RecipeInput(1, "A", D("100"), [LineInput("SEMI", D("50"), semi_id=2)])
    b = RecipeInput(2, "B", D("100"), [LineInput("SEMI", D("50"), semi_id=1)])
    assert [s.recipe_id for s in production_plan(1, R([a, b]), D("100"))] == [1, 2]


def _recipe(price="40.00", flour_g="600", sugar_g="400"):
    flour = PriceFactory(price=D(price), ingredient=IngredientFactory(name="Борошно", unit="kg")).ingredient
    sugar = PriceFactory(price=D("30.00"), ingredient=IngredientFactory(name="Цукор", unit="kg")).ingredient
    rec = RecipeFactory(name="Печиво", kind="PRODUCT", piece_mass_g=D("50"))
    v = rec.versions.create(no=1, status="APPROVED", yield_g=D("1000"), process="Замісити тісто.\nВипікати 12 хв.")
    RecipeLine.objects.create(version=v, pos=1, type="RAW", ingredient=flour, qty=D(flour_g))
    RecipeLine.objects.create(version=v, pos=2, type="RAW", ingredient=sugar, qty=D(sugar_g))
    return rec, flour, sugar


@pytest.mark.django_db
def test_scenario_copies_version_and_compares_prices(make_client):
    rec, flour, _sugar = _recipe()
    c = make_client("TECHNOLOGIST")
    sid = c.post("/api/scenarios/", {"recipe": rec.pk}, format="json").data["id"]
    s = Scenario.objects.get(pk=sid)
    assert s.lines.count() == 2 and s.yield_g == D("1000")
    lines = [
        {"type": "RAW", "ingredient": flour.pk, "qty": "600", "unit": "g", "price": "50.00"},
        {"type": "RAW", "ingredient": _sugar.pk, "qty": "300", "unit": "g"},
    ]
    resp = c.patch(f"/api/scenarios/{sid}/", {"lines": lines, "yield_g": "900"}, format="json")
    assert resp.status_code == 200, resp.data
    data = c.get(f"/api/scenarios/{sid}/compare/").data
    # base: 0.6 × 40 + 0.4 × 30 = 36 per kg; scenario: (0.6 × 50 + 0.3 × 30) / 0.9 = 43.33 per kg
    assert data["base"]["cost_per_kg"] == "36.00"
    assert data["scenario_totals"]["cost_per_kg"] == "43.33"
    assert data["cost_change_pct"] == "20.37"
    changed = {ln["name"]: ln["changed"] for ln in data["lines"]}
    assert changed == {"Борошно": True, "Цукор": True}
    # the approved version itself has not changed
    assert rec.current_version().lines.get(pos=2).qty == D("400")


@pytest.mark.django_db
def test_scenario_for_another_cake_diameter(make_client):
    rec, flour, sugar = _recipe()
    box = IngredientFactory(name="Коробка", unit="pcs")
    RecipeLine.objects.create(version=rec.current_version(), pos=3, type="PACK", ingredient=box, qty=D("1"), unit="pcs")
    c = make_client("TECHNOLOGIST")
    body = {"recipe": rec.pk, "diameter_from": "20", "diameter_to": "16"}
    resp = c.post("/api/scenarios/", body, format="json")
    assert resp.status_code == 201, resp.data
    s = Scenario.objects.get(pk=resp.data["id"])
    # k = (16/20)^2 = 0.64: raw materials and yield scale, the box stays one per cake
    assert s.name == "Печиво — Ø 20 → 16 см"
    assert s.yield_g == D("640")
    qty = {ln.ingredient_id: ln.qty for ln in s.lines.all()}
    assert qty == {flour.pk: D("384"), sugar.pk: D("256"), box.pk: D("1")}
    assert "0.6400" in s.comment
    # the approved version itself has not changed
    assert rec.current_version().lines.get(pos=1).qty == D("600")
    # with the height as well: × 4/5
    body |= {"height_from": "5", "height_to": "4"}
    s = Scenario.objects.get(pk=c.post("/api/scenarios/", body, format="json").data["id"])
    assert s.yield_g == D("512") and s.name.endswith("висота 5 → 4 см")


@pytest.mark.django_db
def test_scenario_diameter_needs_both_values(make_client):
    rec, *_ = _recipe()
    c = make_client("TECHNOLOGIST")
    resp = c.post("/api/scenarios/", {"recipe": rec.pk, "diameter_from": "20"}, format="json")
    assert resp.status_code == 400 and "diameter_to" in resp.data
    body = {"recipe": rec.pk, "height_from": "5", "height_to": "4"}
    assert c.post("/api/scenarios/", body, format="json").status_code == 400
    zero = {"recipe": rec.pk, "diameter_from": "0", "diameter_to": "16"}
    assert c.post("/api/scenarios/", zero, format="json").status_code == 400


@pytest.mark.django_db
def test_scenario_permissions(make_client):
    rec, *_ = _recipe()
    assert make_client("PRODUCTION").get("/api/scenarios/").status_code == 403
    assert make_client("ECONOMIST").post("/api/scenarios/", {"recipe": rec.pk}, format="json").status_code == 403
    c = make_client("TECHNOLOGIST")
    sid = c.post("/api/scenarios/", {"recipe": rec.pk}, format="json").data["id"]
    assert make_client("ECONOMIST").get(f"/api/scenarios/{sid}/compare/").status_code == 200
    assert c.delete(f"/api/scenarios/{sid}/").status_code == 204
    assert Scenario.all_objects.get(pk=sid).deleted_at is not None


@pytest.mark.django_db
def test_writeoff_from_recipe_and_scenario(make_client):
    rec, flour, _sugar = _recipe()
    c = make_client("TECHNOLOGIST")
    doc = c.post("/api/writeoffs/", {"recipe": rec.pk, "batch_g": "5000", "purpose": "Нова ваніль"}, format="json")
    assert doc.status_code == 201, doc.data
    lines = {ln["name"]: (ln["qty"], ln["amount"]) for ln in doc.data["lines"]}
    assert lines == {"Борошно": ("3.000", "120.0000"), "Цукор": ("2.000", "60.0000")}

    sid = c.post("/api/scenarios/", {"recipe": rec.pk}, format="json").data["id"]
    c.patch(
        f"/api/scenarios/{sid}/",
        {"lines": [{"type": "RAW", "ingredient": flour.pk, "qty": "1000", "unit": "g", "price": "45"}]},
        format="json",
    )
    doc2 = c.post("/api/writeoffs/", {"scenario": sid, "batch_g": "2000"}, format="json").data
    assert [(ln["name"], ln["qty"], ln["amount"]) for ln in doc2["lines"]] == [("Борошно", "2.000", "90.0000")]
    assert doc2["recipe"] == rec.pk and doc2["scenario"] == sid

    # the economist sees amounts; the production line has no access to trials at all
    hidden = make_client("ECONOMIST").get(f"/api/writeoffs/{doc.data['id']}/").data
    assert hidden["lines"][0]["amount"] is not None
    assert make_client("PRODUCTION").get(f"/api/writeoffs/{doc.data['id']}/").status_code == 403


@pytest.mark.django_db
def test_writeoff_post_export_and_act(make_client):
    rec, flour, _sugar = _recipe()
    flour.external_id = "guid-flour"
    flour.save()
    c = make_client("TECHNOLOGIST")
    pk = c.post("/api/writeoffs/", {"recipe": rec.pk, "batch_g": "1000"}, format="json").data["id"]
    assert c.get(f"/api/writeoffs/{pk}/export-1c/").status_code == 400  # a draft is not exported
    posted = c.post(f"/api/writeoffs/{pk}/post/").data
    assert posted["status"] == "POSTED" and posted["number"].startswith("СП-")
    assert c.post(f"/api/writeoffs/{pk}/post/").data["number"] == posted["number"]  # idempotent
    resp = c.get(f"/api/writeoffs/{pk}/export-1c/")
    body = resp.json()
    assert body["format"] == "cakeerp-writeoff/1"
    assert body["lines"][0]["item_guid"] == "guid-flour"
    assert body["not_linked_to_1c"] == ["Цукор"]
    act = c.get(f"/api/writeoffs/{pk}/act/")
    assert act["Content-Type"] == "application/pdf" and act.content.startswith(b"%PDF")
    assert c.post(f"/api/writeoffs/{pk}/cancel/").data["status"] == "CANCELLED"


@pytest.mark.django_db
def test_writeoff_validation(make_client):
    rec, *_ = _recipe()
    u = make_client("TECHNOLOGIST").user
    with pytest.raises(DomainError):
        services.create_writeoff(rec, D("0"), u)
    empty = RecipeFactory(name="Порожня")
    with pytest.raises(DomainError):
        services.create_writeoff(empty, D("1000"), u)
    c = make_client("TECHNOLOGIST")
    assert c.post("/api/writeoffs/", {"batch_g": "100"}, format="json").status_code == 400
    assert make_client("VIEWER").post("/api/writeoffs/", {"recipe": rec.pk, "batch_g": "100"}).status_code == 403
    assert WriteOff.objects.count() == 0


@pytest.mark.django_db
def test_line_recipe_scales_without_prices(make_client):
    rec, *_ = _recipe()
    c = make_client("PRODUCTION")
    resp = c.get(f"/api/recipes/{rec.pk}/line-recipe/?target_kg=25").data
    assert resp["target_kg"] == "25.000"
    data = resp["sections"]
    assert data[0]["need_kg"] == "25.000"
    assert [(ln["name"], ln["qty"], ln["unit"]) for ln in data[0]["lines"]] == [
        ("Борошно", "15.000", "kg"),
        ("Цукор", "10.000", "kg"),
    ]
    assert "price" not in str(data)
    by_pcs = c.get(f"/api/recipes/{rec.pk}/line-recipe/?pcs=100").data
    assert by_pcs["sections"][0]["need_kg"] == "5.000"
    assert c.get(f"/api/recipes/{rec.pk}/line-recipe/?target_kg=-1").status_code == 400
    pdf = c.get(f"/api/recipes/{rec.pk}/line-recipe-pdf/?target_kg=25")
    assert pdf["Content-Type"] == "application/pdf"


@pytest.mark.django_db
def test_line_recipe_pcs_needs_piece_mass(make_client):
    rec = RecipeFactory(name="Без маси")
    rec.versions.create(no=1, status="APPROVED", yield_g=D("1000"))
    assert make_client().get(f"/api/recipes/{rec.pk}/line-recipe/?pcs=10").status_code == 400


@pytest.mark.django_db
def test_instruction_autofill_save_and_pdf(make_client):
    rec, *_ = _recipe()
    rec.storage = "при температурі 18 °C"
    rec.shelf_life_hours = 720
    rec.save()
    c = make_client("TECHNOLOGIST")
    data = c.get(f"/api/recipes/{rec.pk}/instruction/").data
    sec = {s["key"]: s for s in data["sections"]}
    assert len(sec) == 8 and all(s["auto"] for s in sec.values())
    assert sec["process"]["text"].startswith("Замісити тісто")
    assert "Борошно" in sec["raw"]["text"]
    assert "720 год" in sec["storage"]["text"]
    assert "ккал" in sec["quality"]["text"]

    resp = c.put(
        f"/api/recipes/{rec.pk}/instruction/",
        {"number": "ТІ 10.71-001", "sections": {"safety": "Працювати в рукавичках.", "scope": "  ", "bad": "x"}},
        format="json",
    )
    assert resp.status_code == 200, resp.data
    sec = {s["key"]: s for s in resp.data["sections"]}
    assert resp.data["number"] == "ТІ 10.71-001"
    assert sec["safety"] == {**sec["safety"], "text": "Працювати в рукавичках.", "auto": False}
    assert sec["scope"]["auto"] is True
    assert (
        make_client("PRODUCTION")
        .put(f"/api/recipes/{rec.pk}/instruction/", {"sections": {}}, format="json")
        .status_code
        == 403
    )
    pdf = make_client("PRODUCTION").get(f"/api/recipes/{rec.pk}/instruction-pdf/")
    assert pdf["Content-Type"] == "application/pdf" and pdf.content.startswith(b"%PDF")


@pytest.mark.django_db
def test_scenario_accepts_new_raw_and_semi_lines(make_client):
    rec, flour, _sugar = _recipe()
    cocoa = PriceFactory(price=D("200.00"), ingredient=IngredientFactory(name="Какао", unit="kg")).ingredient
    cream = RecipeFactory(name="Крем", kind="SEMI")
    v = cream.versions.create(no=1, status="APPROVED", yield_g=D("1000"))
    RecipeLine.objects.create(version=v, pos=1, type="RAW", ingredient=cocoa, qty=D("1000"))
    c = make_client("TECHNOLOGIST")
    sid = c.post("/api/scenarios/", {"recipe": rec.pk}, format="json").data["id"]
    lines = [
        {"pos": 1, "type": "RAW", "ingredient": flour.pk, "qty": "600", "unit": "g"},
        {"pos": 2, "type": "RAW", "ingredient": cocoa.pk, "qty": "50", "unit": "g"},
        {"pos": 3, "type": "SEMI", "semi": cream.pk, "qty": "100", "unit": "g"},
    ]
    resp = c.patch(f"/api/scenarios/{sid}/", {"lines": lines}, format="json")
    assert resp.status_code == 200, resp.data
    data = c.get(f"/api/scenarios/{sid}/compare/").data
    assert data["scenario_totals"]["kcal"] is None  # no nutrition facts in raw materials: unknown, not zero
    rows = {r["name"]: r for r in data["lines"]}
    assert rows["Какао"]["qty_before"] is None and rows["Какао"]["cost_after"] == "10.00"
    assert rows["Крем"]["qty_before"] is None and rows["Крем"]["cost_after"] == "20.00"
    assert rows["Цукор"]["qty_after"] is None  # removed line stays in the comparison
    bad = [{"pos": 1, "type": "SEMI", "qty": "10", "unit": "g"}]
    assert c.patch(f"/api/scenarios/{sid}/", {"lines": bad}, format="json").status_code == 400
