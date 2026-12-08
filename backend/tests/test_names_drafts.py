"""Назви з 1С і синоніми, напівфабрикати з 1С у складі, розбір і масове затвердження чернеток, заповнення харчової цінності."""

from decimal import Decimal as D
from io import BytesIO

import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.catalog import nutrition_xlsx, typical
from apps.catalog.models import Ingredient
from apps.core.models import AuditLog
from apps.integration_1c import matching, services, workbook
from apps.recipes.models import Recipe, RecipeAlias, RecipeLine, RecipeVersion
from apps.recipes.selectors import draft_review

from .factories import IngredientFactory, LineFactory, PriceFactory, RecipeFactory, UserFactory, VersionFactory

pytestmark = pytest.mark.django_db
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def pkg(**sections):
    return {"format": "cakeerp-1c/1", **sections}


def items():
    return [
        {"guid": "g-flour", "name": "Борошно пшеничне вищого гатунку", "unit": "кг"},
        {"guid": "g-cream", "name": "Крем заварний", "unit": "кг"},  # a semi: 1C lists it among raw items
        {"guid": "g-sponge", "name": "Корж бісквітний", "unit": "шт"},
    ]


# ---- semis that 1C sends as raw items -------------------------------------------------------------------------


def test_semi_sent_as_an_item_becomes_a_semi_line_and_is_hidden_from_raw():
    services.run_import(pkg(items=items()), None)
    assert Ingredient.objects.filter(external_id="g-cream").exists()
    entry = services.run_import(
        pkg(
            norm_products=[{"product_guid": "g-cream", "product_name": "Крем заварний", "product_kind": "SEMI"}],
            norms=[
                {"product_guid": "g-cream", "product_name": "Крем заварний", "unit": "кг", "date": "2026-12-01",
                 "lines": [{"item_guid": "g-flour", "qty": "0.2"}]},
                {"product_guid": "g-sponge", "product_name": "Корж бісквітний", "unit": "шт", "piece_mass_kg": "0.3",
                 "date": "2026-12-01", "lines": [{"item_guid": "g-flour", "qty": "0.25"}]},
                {"product_guid": "g-cake", "product_name": "Торт", "unit": "кг", "date": "2026-12-01",
                 "lines": [{"item_guid": "g-cream", "qty": "0.4"}, {"item_guid": "g-sponge", "qty": "2"}]},
            ],
        ),
        None,
    )  # fmt: skip
    assert entry.errors == []
    cake = Recipe.objects.get(external_id="g-cake")
    lines = list(cake.versions.get().lines.order_by("pos"))
    assert [(ln.type, ln.semi.external_id, ln.qty) for ln in lines] == [
        ("SEMI", "g-cream", D("400.000")),
        ("SEMI", "g-sponge", D("600.000")),  # 2 pieces × 300 g
    ]
    # the raw-item copies of the semis are hidden: they are not raw material
    assert not Ingredient.objects.filter(external_id__in=["g-cream", "g-sponge"]).exists()
    assert Recipe.objects.get(external_id="g-cream").kind == "SEMI"


def test_relink_repairs_drafts_loaded_before_the_fix_and_keeps_approved_versions():
    flour = IngredientFactory(name="Борошно", external_id="g-flour")
    cream_item = IngredientFactory(name="Крем заварний", external_id="g-cream")
    cream = RecipeFactory(name="Крем заварний", external_id="g-cream")
    LineFactory(version=VersionFactory(recipe=cream), ingredient=flour, qty=D("200"))
    cake = RecipeFactory(name="Торт", kind="PRODUCT", external_id="g-cake")
    draft = LineFactory(version=VersionFactory(recipe=cake, no=2), ingredient=cream_item, qty=D("400"))
    approved = LineFactory(version=VersionFactory(recipe=cake, no=1, status="APPROVED"), ingredient=cream_item)

    stats = services.relink_semis()

    draft.refresh_from_db()
    approved.refresh_from_db()
    assert (draft.type, draft.semi_id, draft.ingredient_id, draft.qty) == ("SEMI", cream.pk, None, D("400"))
    assert approved.ingredient_id == cream_item.pk  # an approved version is immutable
    assert stats["lines"] == 1 and "items_hidden" not in stats  # still referenced by the approved version
    assert services.relink_semis() == {}  # idempotent


def test_a_pack_with_a_1c_norm_stays_packaging_without_a_remark():
    """«Контейнер … пачка 1000шт» має в 1С норматив (пачка → контейнери), але це пакування, а не НФ."""
    cup = IngredientFactory(name="Контейнер ПЕТ", unit="pcs", kind="RAW", external_id="g-cup")
    pack_item = IngredientFactory(name="Контейнер ПЕТ пачка 1000шт", unit="pcs", kind="RAW", external_id="g-pack")
    pack = RecipeFactory(name="Контейнер ПЕТ пачка 1000шт", external_id="g-pack")
    LineFactory(version=VersionFactory(recipe=pack), ingredient=cup, qty=D("1000"), unit="pcs")
    cake = RecipeFactory(name="Тістечко", kind="PRODUCT", external_id="g-cake")
    line = LineFactory(version=VersionFactory(recipe=cake), ingredient=pack_item, qty=D("1"), unit="pcs")
    boxed = IngredientFactory(name="Коробка", kind="PACK", external_id="g-box")
    RecipeFactory(name="Коробка", external_id="g-box")
    box_line = LineFactory(version=line.version, ingredient=boxed, qty=D("1"), unit="pcs", pos=2)

    res = services.Result()
    services.relink_semis(res)

    line.refresh_from_db()
    box_line.refresh_from_db()
    assert res.errors == []
    assert (line.ingredient_id, line.semi_id) == (pack_item.pk, None)
    assert (box_line.ingredient_id, box_line.semi_id) == (boxed.pk, None)


def test_a_piece_item_whose_1c_norm_has_no_lines_yet_stays_an_item_silently():
    box = IngredientFactory(name="Контейнер ПЕТ пачка 1200шт", unit="pcs", kind="RAW", external_id="g-pack2")
    RecipeFactory(name="Контейнер ПЕТ пачка 1200шт", external_id="g-pack2", kind="PRODUCT")  # no versions
    cake = RecipeFactory(name="Еклер", kind="PRODUCT", external_id="g-ecl")
    line = LineFactory(version=VersionFactory(recipe=cake), ingredient=box, qty=D("1"), unit="pcs")

    res = services.Result()
    services.relink_semis(res)

    line.refresh_from_db()
    assert res.errors == [] and (line.ingredient_id, line.semi_id) == (box.pk, None)


def test_prices_of_semis_are_skipped_not_reported():
    RecipeFactory(name="Крем", external_id="g-cream")
    entry = services.run_import(
        pkg(prices=[{"item_guid": "g-cream", "date": "2026-12-01", "price_type": "", "price": "100"}]), None
    )
    assert entry.errors == [] and entry.stats["prices"] == {"semis": 1}


# ---- names from 1C and aliases --------------------------------------------------------------------------------


def test_1c_renames_a_recipe_and_the_old_name_stays_searchable(make_client):
    rec = RecipeFactory(name="Торт Наполеон", kind="PRODUCT", external_id="g-nap")
    services.run_import(
        pkg(norms=[{"product_guid": "g-nap", "product_name": "Торт «Наполеон» класичний", "unit": "кг",
                    "date": "2026-12-01", "lines": [{"item_guid": "g-flour", "qty": 1}]}],
            items=[{"guid": "g-flour", "name": "Борошно", "unit": "кг"}]),
        None,
    )  # fmt: skip
    rec.refresh_from_db()
    assert rec.name == "Торт «Наполеон» класичний"
    c = make_client("TECHNOLOGIST")
    found = c.get("/api/recipes/", {"search": "Торт Наполеон"}).data["results"]
    assert [r["id"] for r in found] == [rec.pk]
    assert found[0]["other_names"] == ["Торт Наполеон"]


def test_canonical_names_match_old_russian_names():
    assert matching.canonical("Мука пшеничная в/с") == "борошно пшеничне вищого гатунку"
    assert matching.similarity("Яйца куриные", "Яйце куряче") == 1.0
    assert matching.similarity("Сахар белый", "Цукор білий") == 1.0
    assert matching.normalize("Мука пшеничная в/с") == "мука пшеничная в с"  # alias keys are not translated


def make_book(rows_by_sheet):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in rows_by_sheet.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xlsx_uses_1c_recipes_and_items_by_old_names():
    flour = IngredientFactory(name="Борошно пшеничне вищого гатунку", external_id="g-flour")
    cream = RecipeFactory(name="Крем заварний", external_id="g-cream")
    matching.remember_recipe_alias(cream, "Крем заварной", "1C", confirmed=True)
    raw = make_book({
        "Торти": [
            ["Крем заварной"],
            ["Сырьё Мука пшеничная в/с", None, "кг", 0.3],
            [None, None, None, 0.3],
            [],
            ["Торт Новий"],
            ["П/Ф Крем заварной", None, "кг", 0.5],
            ["Сырьё Мука пшеничная в/с", None, "кг", 0.5],
            [None, None, None, 1],
        ]
    })  # fmt: skip
    entry = services.import_workbook(raw, UserFactory())
    assert entry.stats["recipes"]["from_1c"] == 1  # the 1C recipe keeps its norms: no draft from the file
    assert not cream.versions.exists()
    new = Recipe.objects.get(name="Торт Новий")
    lines = list(new.versions.get().lines.order_by("pos"))
    assert (lines[0].type, lines[0].semi_id) == ("SEMI", cream.pk)
    assert lines[1].ingredient_id == flour.pk  # «Мука пшеничная в/с» = «Борошно пшеничне вищого гатунку»
    assert not Ingredient.objects.filter(external_id="").exists()


def test_link_recipe_and_bulk_link_api(make_client):
    c = make_client("TECHNOLOGIST")
    target = RecipeFactory(name="Крем заварний", external_id="g-cream")
    source = RecipeFactory(name="Крем заварной", origin="xlsx: Крем")
    parent_line = LineFactory(type="SEMI", ingredient=None, semi=source, qty=D("100"))
    res = c.get("/api/integration/1c/unmatched/", {"type": "recipe"})
    assert res.status_code == 200
    row = res.data["results"][0]
    assert row["id"] == source.pk and row["candidates"][0]["id"] == target.pk and row["used_in"] == 1

    res = c.post(
        "/api/integration/1c/link-bulk/",
        {"entity": "recipe", "pairs": [{"record": source.pk, "target": target.pk}, {"record": 999999, "target": 1}]},
        format="json",
    )
    assert res.status_code == 200 and res.data["linked"] == 1 and len(res.data["remarks"]) == 1
    parent_line.refresh_from_db()
    assert parent_line.semi_id == target.pk
    assert Recipe.all_objects.get(pk=source.pk).deleted_at is not None
    assert RecipeAlias.objects.get(alias_key="крем заварной").recipe == target

    flour = IngredientFactory(name="Борошно пшеничне", external_id="g-flour")
    old = IngredientFactory(name="Мука пшеничная")
    res = c.post("/api/integration/1c/link-bulk/", {"pairs": [{"record": old.pk, "target": flour.pk}]}, format="json")
    assert res.data == {"linked": 1, "remarks": []}
    viewer = make_client("VIEWER")
    assert viewer.post("/api/integration/1c/link-bulk/", {"pairs": []}, format="json").status_code == 403


# ---- drafts: ready for approval and bulk approval --------------------------------------------------------------


def drafts_fixture():
    priced = PriceFactory(price=D("20")).ingredient
    unpriced = IngredientFactory(name="Без ціни", external_id="g-x")
    ready = RecipeFactory(name="А готова", kind="PRODUCT", external_id="g-a")
    LineFactory(version=VersionFactory(recipe=ready, no=1), ingredient=priced, qty=D("1000"))
    bad = RecipeFactory(name="Б без ціни", kind="PRODUCT", external_id="g-b")
    LineFactory(version=VersionFactory(recipe=bad, no=1), ingredient=unpriced, qty=D("1000"))
    priced.external_id = "g-p"
    priced.save()
    return ready, bad


def test_drafts_review_filters_and_summary(make_client):
    ready, bad = drafts_fixture()
    c = make_client("TECHNOLOGIST")
    rows = c.get("/api/recipe-versions/drafts/", {"refresh": 1}).data["results"]
    assert [(r["name"], r["ready"]) for r in rows] == [("А готова", True), ("Б без ціни", False)]
    assert rows[1]["issues"] == ["рядок 1: немає ціни"] or "немає ціни" in rows[1]["issues"][0]
    only_ready = c.get("/api/recipe-versions/drafts/", {"ready": "true"}).data["results"]
    assert [r["recipe"] for r in only_ready] == [ready.pk]
    by_reason = c.get("/api/recipe-versions/drafts/", {"reason": "price_missing"}).data["results"]
    assert [r["recipe"] for r in by_reason] == [bad.pk]
    summary = c.get("/api/recipe-versions/drafts-summary/").data
    assert summary["total"] == 2 and summary["ready"] == 1 and summary["reasons"][0]["code"] == "price_missing"


def test_bulk_approval_only_for_head_technologist_and_only_ready(make_client):
    ready, bad = drafts_fixture()
    tech = make_client("TECHNOLOGIST")
    assert tech.post("/api/recipe-versions/approve-drafts/", {}, format="json").status_code == 403
    head = make_client("HEAD_TECHNOLOGIST")
    bad_version = bad.versions.get()
    res = head.post("/api/recipe-versions/approve-drafts/", {"versions": [bad_version.pk]}, format="json")
    assert res.data["approved"] == 0 and "немає ціни" in res.data["skipped"][0]["reason"]
    res = head.post("/api/recipe-versions/approve-drafts/", {}, format="json")
    assert res.status_code == 200 and res.data == {"approved": 1, "skipped": []}
    v = ready.versions.get()
    assert v.status == "APPROVED" and v.approved_by == head.user and v.approved_at is not None
    assert AuditLog.objects.filter(entity="recipes.recipeversion", entity_id=v.pk, action="approve").exists()
    assert [r["recipe"] for r in draft_review()] == [bad.pk]  # the cache was reset


def test_new_draft_over_approved_version_is_checked_itself():
    ing = PriceFactory(price=D("20")).ingredient
    ing.external_id = "g-p"
    ing.save()
    rec = RecipeFactory(name="Виріб", kind="PRODUCT", external_id="g-r")
    LineFactory(version=VersionFactory(recipe=rec, no=1, status="APPROVED"), ingredient=ing)
    draft = VersionFactory(recipe=rec, no=2)  # empty composition
    rows = draft_review(fresh=True)
    assert [(r["version"], r["ready"], r["issues"]) for r in rows] == [(draft.pk, False, ["no_lines"])]
    assert RecipeVersion.objects.get(pk=draft.pk).status == "DRAFT"


def test_drafts_over_approved_versions_are_checked_in_one_snapshot(django_assert_max_num_queries):
    """Регресія: кожна чернетка поверх затвердженої версії рахувалася окремо (~150 запитів), на Render — хвилина."""
    ing = PriceFactory(price=D("20")).ingredient
    ing.external_id = "g-p"
    ing.save()
    cream = RecipeFactory(name="Крем", kind="SEMI", external_id="g-c")
    LineFactory(version=VersionFactory(recipe=cream, no=1, status="APPROVED"), ingredient=ing)
    LineFactory(version=VersionFactory(recipe=cream, no=2), ingredient=ing, qty=D("1200"))  # a new norm from 1C
    for i in range(15):
        cake = RecipeFactory(name=f"Торт {i}", kind="PRODUCT", external_id=f"g-t{i}")
        LineFactory(version=VersionFactory(recipe=cake, no=1, status="APPROVED"), type="SEMI", ingredient=None,
                    semi=cream, qty=D("500"))  # fmt: skip
        v = VersionFactory(recipe=cake, no=2)
        LineFactory(version=v, type="SEMI", ingredient=None, semi=cream, qty=D("400"))
        LineFactory(version=v, ingredient=ing, qty=D("600"))
    with django_assert_max_num_queries(20):
        rows = draft_review(fresh=True)
    assert len(rows) == 16 and all(r["ready"] for r in rows), rows


# ---- KBZHV: what is missing and how to fill it fast ------------------------------------------------------------


def test_typical_values_match_1c_names():
    assert typical.suggest("Борошно пшеничне вищого гатунку мішок 50 кг").title.startswith("Борошно пшеничне вищого")
    assert typical.suggest("Мука пшеничная в/с").title.startswith("Борошно пшеничне вищого")
    assert typical.suggest("Цукрова пудра").title == "Цукрова пудра"
    assert typical.suggest("Цукор білий кристалічний мішок 50 кг").title == "Цукор білий"
    assert typical.suggest("Вершки рослинні 26%") is None  # vegetable cream differs too much between brands
    assert typical.suggest("Борошно фундучне") is None
    for t in typical.TABLE:
        assert t.protein + t.fat + t.carbs + t.fiber <= 100 and t.sugar_pct <= t.dry_matter_pct and t.sat_fat <= t.fat


def test_stats_and_template_of_used_raw_with_suggestions(make_client):
    flour = IngredientFactory(name="Борошно пшеничне вищого гатунку", external_id="g1", kind="RAW")
    IngredientFactory(name="Цвяхи", external_id="g2", kind="RAW")  # not in any recipe
    cocoa = IngredientFactory(name="Невідома добавка", external_id="g3", kind="RAW", protein=D("1"), fat=D("1"),
                              carbs=D("1"), dry_matter_pct=D("90"))  # fmt: skip
    LineFactory(version=VersionFactory(recipe=RecipeFactory()), ingredient=flour)
    LineFactory(version=VersionFactory(recipe=RecipeFactory()), ingredient=flour)
    LineFactory(version=VersionFactory(recipe=RecipeFactory()), ingredient=cocoa)
    s = nutrition_xlsx.stats()
    assert s["raw_total"] == 3 and s["used"] == 2 and s["used_missing_kbzhv"] == 1
    assert s["used_missing_with_typical"] == 1 and s["unused_missing"] == 1

    c = make_client("TECHNOLOGIST")
    res = c.get("/api/ingredients/nutrition-template/", {"used": 1, "suggest": 1})
    ws = openpyxl.load_workbook(BytesIO(res.content)).worksheets[0]
    header = [cell.value for cell in ws[1]]
    assert header[-2:] == ["У рецептурах", "Підказка (перевірте!)"]
    row = {h: cell for h, cell in zip(header, ws[2], strict=False)}
    assert row["Найменування"].value == flour.name and row["У рецептурах"].value == 2
    assert row["Білки, г/100 г"].value == 10.3 and row["Білки, г/100 г"].fill.fgColor.rgb.endswith("FFF2B3")
    assert "Борошно пшеничне вищого гатунку" in row["Підказка (перевірте!)"].value
    assert ws.max_row == 3  # only the raw materials used in recipes

    # the filled template goes back through the usual upload
    buf = BytesIO()
    ws.parent.save(buf)
    up = SimpleUploadedFile("kbzhv.xlsx", buf.getvalue(), content_type=XLSX)
    res = c.post("/api/ingredients/nutrition-import/", {"file": up}, format="multipart")
    assert res.status_code == 200 and res.data["updated"] == 1, res.data
    flour.refresh_from_db()
    assert flour.protein == D("10.300") and flour.dry_matter_pct == D("85.5000")
    assert c.get("/api/ingredients/nutrition-stats/").data["used_missing_kbzhv"] == 0


SOLIDS_SHEET = [
    ["РАСЧЕТ содержания сахара и жира"],
    ["Наименование сырья", "Содер. сух. в-в", "Затраты сырья на 1 т", None, None, None, "Жиры", None, "Сахар"],
    [None, None, "в натуре", None, None, "в сухих веществах", "%", "факт", "%", "факт"],
    ["Мука пшеничная в/с", 85.5, 369.86, None, None, 316.2, None, 0, None, 0],
    ["Сахар белый кристал.", 99.85, 369.86, None, None, 369.3, None, 0, 99.8, 369.1],
    ["Кефир", "80", 10, None, None, 8, 2.5, None, None, None],
    ["ИТОГО:", None, 1356.23],
    ["ХжираСВ=", 70.8, "х100"],
]


def test_parse_solids_reads_calculation_sheets():
    raw = make_book({"Расчет влага": SOLIDS_SHEET, "Другий": [*SOLIDS_SHEET[1:3], ["Кефир", 8.6, 1, None, None, 1, 2]]})
    rows = workbook.parse_solids(raw)
    assert [(r.name, r.dry, r.fat, r.sugar) for r in rows] == [
        ("Мука пшеничная в/с", D("85.5"), None, None),
        ("Сахар белый кристал.", D("99.85"), None, D("99.8")),
        ("Кефир", D("80"), D("2.5"), None),
        ("Кефир", D("8.6"), D("2"), None),
    ]


def test_solids_from_workbook_fill_only_empty_fields_and_skip_conflicts(make_client):
    flour = IngredientFactory(name="Борошно пшеничне вищого гатунку", external_id="g1", kind="RAW")
    sugar = IngredientFactory(name="Цукор білий кристалічний", external_id="g2", kind="RAW", dry_matter_pct=D("99.9"))
    kefir = IngredientFactory(name="Кефір 2,5%", external_id="g3", kind="RAW")
    matching.remember_alias(kefir, "Кефир", "MANUAL", confirmed=True)
    raw = make_book({"Расчет влага": SOLIDS_SHEET, "Другий": [*SOLIDS_SHEET[1:3], ["Кефир", 8.6, 1, None, None, 1, 2]]})
    c = make_client("TECHNOLOGIST")
    up = lambda: SimpleUploadedFile("book.xlsx", raw, content_type=XLSX)  # noqa: E731
    dry = c.post("/api/ingredients/solids-from-workbook/?dry_run=1", {"file": up()}, format="multipart").data
    assert dry["dry_run"] and dry["names"] == 3 and dry["matched"] == 3
    flour.refresh_from_db()
    assert flour.dry_matter_pct is None
    res = c.post("/api/ingredients/solids-from-workbook/", {"file": up()}, format="multipart").data
    by_name = {r["name"]: r for r in res["rows"]}
    assert by_name["Мука пшеничная в/с"]["filled"] == ["dry_matter_pct"]
    assert by_name["Сахар белый кристал."]["filled"] == ["sugar_pct"]  # dry matter was already set
    assert by_name["Кефир"]["filled"] == [] and "різні значення" in by_name["Кефир"]["note"]
    flour.refresh_from_db()
    sugar.refresh_from_db()
    assert flour.dry_matter_pct == D("85.5") and sugar.dry_matter_pct == D("99.9") and sugar.sugar_pct == D("99.8")
    assert RecipeLine.objects.count() == 0
