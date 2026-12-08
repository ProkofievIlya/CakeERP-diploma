"""Stage 2: push from 1C (token, idempotency), prices and norms sections, name matching, the technologist's xlsx."""

import json
from decimal import Decimal as D
from io import BytesIO
from pathlib import Path

import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient

from apps.catalog.models import Ingredient, IngredientAlias, Price
from apps.core.exceptions import DomainError
from apps.integration_1c import matching, services, workbook
from apps.integration_1c.models import ExchangeLog
from apps.recipes.models import Recipe, RecipeLine

from .factories import IngredientFactory, PriceFactory, RecipeFactory, UserFactory

pytestmark = pytest.mark.django_db
TOKEN = "test-token-123"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def package(**extra):
    data = {
        "format": "cakeerp-1c/1",
        "package_id": "pkg-1",
        "base": "TEST_BASE",
        "items": [
            {"guid": "g-flour", "name": "Борошно пшеничне в/г", "unit": "кг", "code": "00-001", "group": "Сировина",
             "ean": "4820000000017", "shelf_life_days": 180},
            {"guid": "g-egg", "name": "Яйце куряче", "unit": "кг"},
            {"guid": "g-box", "name": "Коробка 20×20", "unit": "шт", "kind": "PACK"},
        ],
        "prices": [
            {"item_guid": "g-flour", "date": "2026-12-01", "price_type": "Закупівельна", "price": "15,40"},
            {"item_guid": "g-flour", "date": "2026-12-01", "price_type": "Роздрібна", "price": "30"},
            {"item_guid": "nope", "date": "2026-12-01", "price_type": "Закупівельна", "price": "1"},
        ],
        "norms": [
            {"product_guid": "g-biscuit", "product_name": "Бісквіт класичний", "unit": "кг",
             "date": "2026-12-04", "lines": [{"item_guid": "g-flour", "qty": "0,4"}, {"item_guid": "g-egg", "qty": 0.5}]},
            {"product_guid": "g-cake", "product_name": "Тістечко", "unit": "шт", "piece_mass_kg": "0,1",
             "date": "2026-12-04", "lines": [{"item_guid": "g-biscuit", "qty": 0.08}, {"item_guid": "g-box", "qty": 1}]},
            {"product_guid": "g-bad", "product_name": "Зламаний", "date": "2026-12-04",
             "lines": [{"item_guid": "missing", "qty": 1}]},
        ],
    }  # fmt: skip
    data["norms"].reverse()  # the product comes before its semi: order must not matter
    data.update(extra)
    return data


def push(body, token=TOKEN):
    c = APIClient()
    headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
    return c.post("/api/integration/1c/push/", json.dumps(body), content_type="application/json", **headers)


# ---- push ------------------------------------------------------------------------------------------------------


def test_push_is_off_without_token_and_checks_the_token():
    assert push(package()).status_code == 503
    with override_settings(ONEC_PUSH_TOKEN=TOKEN):
        assert push(package(), token="wrong").status_code == 401
        assert push(package(), token=None).status_code == 401
        assert push({"format": "other"}).status_code == 400
    assert not ExchangeLog.objects.exists()


@override_settings(ONEC_PUSH_TOKEN=TOKEN, ONEC_PRICE_TYPES="Закупівельна")
def test_push_imports_items_prices_norms_and_ignores_a_repeated_package():
    res = push(package())
    assert res.status_code == 201, res.data
    assert res.data["duplicate"] is False and res.data["status"] == "PARTIAL" and res.data["error_count"] == 2
    entry = ExchangeLog.objects.get()
    assert entry.source == "PUSH" and entry.package_id == "pkg-1" and entry.filename == "Пакет з 1С (TEST_BASE)"
    assert entry.stats["prices"] == {"created": 1, "skipped": 1, "errors": 1}
    assert entry.stats["norms"] == {"recipes_created": 3, "drafts": 2, "errors": 1}  # «Зламаний» waits for its items

    flour = Ingredient.objects.get(external_id="g-flour")
    assert (flour.code_1c, flour.group_1c, flour.ean, flour.shelf_life_days) == (
        "00-001",
        "Сировина",
        "4820000000017",
        180,
    )
    assert flour.price_on() == D("15.4000")

    biscuit = Recipe.objects.get(external_id="g-biscuit")
    v = biscuit.versions.get()
    assert biscuit.kind == "SEMI" and v.status == "DRAFT" and v.yield_g == D("1000")
    assert sorted((ln.ingredient.name, ln.qty) for ln in v.lines.all()) == [
        ("Борошно пшеничне в/г", D("400.000")),
        ("Яйце куряче", D("500.000")),
    ]
    cake = Recipe.objects.get(external_id="g-cake")
    cv = cake.versions.get()
    assert cake.kind == "PRODUCT" and cake.piece_mass_g == D("100.000") and cv.yield_g == D("100.000")
    assert {(ln.type, ln.qty, ln.unit) for ln in cv.lines.all()} == {
        ("SEMI", D("80.000"), "g"),
        ("PACK", D("1.000"), "pcs"),
    }

    again = push(package())
    assert again.status_code == 200 and again.data["duplicate"] is True and again.data["log_id"] == entry.pk
    assert ExchangeLog.objects.count() == 1

    # a new package with the same norms: no new drafts; a changed norm: a new draft next to the old one
    pkg = package(package_id="pkg-2")
    assert push(pkg).status_code == 201
    assert ExchangeLog.objects.get(package_id="pkg-2").stats["norms"]["unchanged"] == 2
    pkg = package(package_id="pkg-3")
    pkg["norms"][2]["lines"][0]["qty"] = "0,45"
    push(pkg)
    assert list(biscuit.versions.values_list("no", "status")) == [(2, "DRAFT"), (1, "DRAFT")]


def test_norms_link_an_existing_recipe_by_name_and_check_units():
    user = UserFactory()
    rec = RecipeFactory(name="Бісквіт класичний", kind="SEMI")
    data = package()
    data["norms"][1]["unit"] = "ящик"
    data["norms"][0]["product_kind"] = "WRONG"
    entry = services.run_import(data, user)
    rec.refresh_from_db()
    assert rec.external_id == "g-biscuit" and entry.stats["norms"]["linked"] == 1
    assert any("невідомий вид продукції" in e for e in entry.errors)


def test_item_ean_must_be_digits_and_shelf_life_not_negative():
    data = package(prices=[], norms=[])
    data["items"][0]["ean"] = "48-20"
    data["items"][1]["shelf_life_days"] = -1
    entry = services.run_import(data, None)
    assert entry.stats["items"]["errors"] == 2
    flour = Ingredient.objects.get(external_id="g-flour")  # a bad barcode is a remark: the item itself is imported
    assert flour.ean == "" and any("штрихкод «48-20» не з цифр" in e for e in entry.errors)
    assert not Ingredient.objects.filter(external_id="g-egg").exists()


def test_item_ean_takes_a_leading_barcode_followed_by_a_note():
    data = package(prices=[], norms=[])
    data["items"][0]["ean"] = "4820000363846 БОКС"
    data["items"][1]["ean"] = "Плівка 400/20"
    entry = services.run_import(data, None)
    assert Ingredient.objects.get(external_id="g-flour").ean == "4820000363846"
    assert entry.stats["items"]["errors"] == 1 and any("«Плівка 400/20» не з цифр" in e for e in entry.errors)


def test_item_units_from_1c_and_unknown_unit_is_a_remark():
    data = package(prices=[], norms=[])
    data["items"] = [
        {"guid": "g-milk", "name": "Молоко", "unit": "Литр"},
        {"guid": "g-film", "name": "Плівка", "unit": "метр", "kind": "PACK"},
        {"guid": "g-salt", "name": "Сіль", "unit": "кг."},
        {"guid": "g-odd", "name": "Дивна сировина", "unit": "тонна"},
        {"guid": "g-gloves", "name": "Рукавички", "unit": "Пара", "kind": "PACK"},  # a counted unit: pieces
    ]
    data["prices"] = [{"item_guid": "g-odd", "date": "2026-12-01", "price_type": "Закупівельна", "price": "5"}]
    entry = services.run_import(data, None)
    units = dict(Ingredient.objects.filter(external_id__startswith="g-").values_list("external_id", "unit"))
    assert units == {"g-milk": "l", "g-film": "m", "g-salt": "kg", "g-odd": "pcs", "g-gloves": "pcs"}
    assert entry.stats["items"] == {"created": 5, "errors": 1}
    assert any("невідома одиниця «тонна», прийнято як шт" in e for e in entry.errors)
    assert entry.stats["prices"]["created"] == 1  # the price of the item with an unknown unit is not lost
    # the hourly exchange sends the same catalogue again: the remark is not repeated
    again = services.run_import(data, None)
    assert again.errors == [] and again.stats["items"] == {"unchanged": 5}


def test_all_remarks_are_kept_in_the_log():
    data = package(norms=[], items=[])
    data["prices"] = [
        {"item_guid": f"nope-{i}", "date": "2026-12-01", "price_type": "Закупівельна", "price": "1"} for i in range(450)
    ]
    entry = services.run_import(data, None)
    assert entry.stats["prices"]["errors"] == 450 and len(entry.errors) == 450


def test_norm_line_in_metres_keeps_the_quantity():
    data = package()
    data["items"].append({"guid": "g-film", "name": "Плівка", "unit": "метр", "kind": "PACK"})
    cake = next(n for n in data["norms"] if n["product_guid"] == "g-cake")
    cake["lines"].append({"item_guid": "g-film", "qty": "0,25"})
    services.run_import(data, UserFactory())
    ln = RecipeLine.objects.get(version__recipe__external_id="g-cake", ingredient__external_id="g-film")
    assert ln.qty == D("0.250") and ln.unit == "pcs"


# ---- matching --------------------------------------------------------------------------------------------------


def test_normalize_and_similarity():
    assert matching.normalize("  Масло  «Вершкове», 82%  ") == "масло вершкове 82%"
    assert matching.normalize("Їжа") == matching.normalize("іжа")
    assert matching.similarity("Цукор пісок", "пісок цукор") == 1.0
    assert matching.similarity("", "x") == 0.0
    assert matching.similarity("Борошно пшеничне", "Борошно пшеничне в/г") > 0.8


def test_candidates_use_word_index_and_threshold():
    a = IngredientFactory(name="Борошно пшеничне в/г", external_id="g1")
    IngredientFactory(name="Цукор білий", external_id="g2")
    pool = matching.Pool(list(Ingredient.objects.exclude(external_id="")))
    found = pool.candidates("Борошно пшеничне")
    assert [c.ingredient for c in found] == [a] and found[0].score > 0.8
    assert pool.candidates("Ваніль") == []


def test_link_moves_lines_prices_aliases_and_hides_the_source():
    user = UserFactory()
    old = IngredientFactory(name="Борошно пшен.", protein=D("10"))
    new = IngredientFactory(name="Борошно пшеничне в/г", external_id="g1")
    PriceFactory(ingredient=old)
    rec = RecipeFactory()
    v = rec.versions.create(no=1, status="APPROVED")
    RecipeLine.objects.create(version=v, type="RAW", ingredient=old, qty=D("100"))
    matching.remember_alias(old, "Борошно пшеничне (старе)", "XLSX", confirmed=False)

    matching.link(old, new, user)

    assert RecipeLine.objects.get().ingredient == new  # the approved version shows the 1C name now
    assert Price.objects.get().ingredient == new
    new.refresh_from_db()
    assert new.protein == D("10")
    assert set(IngredientAlias.objects.filter(ingredient=new, confirmed=True).values_list("name", flat=True)) == {
        "Борошно пшеничне (старе)",
        "Борошно пшен.",
    }
    assert not Ingredient.objects.filter(pk=old.pk).exists()  # soft-deleted
    # next 1C package with the old xlsx name is matched by the confirmed alias
    assert matching.find_by_alias("борошно  пшеничне «старе»") == new


@pytest.mark.parametrize(
    ("src", "dst", "msg"),
    [
        ({"external_id": "g9"}, {"external_id": "g1"}, "уже прив'язано"),
        ({}, {}, "лише до запису з 1С"),
        ({"kind": "PACK"}, {"external_id": "g1"}, "Вид не збігається"),
    ],
)
def test_link_rules(src, dst, msg):
    a, b = IngredientFactory(**src), IngredientFactory(**dst)
    with pytest.raises(DomainError, match=msg):
        matching.link(a, b, UserFactory())
    with pytest.raises(DomainError):
        matching.link(a, a, UserFactory())


def test_1c_item_is_matched_by_confirmed_alias_and_renamed():
    xlsx = IngredientFactory(name="Цукор-пісок")
    matching.remember_alias(xlsx, "Цукор пісок", "MANUAL", confirmed=True)  # linked earlier by a technologist
    entry = services.run_import({"format": "cakeerp-1c/1", "items": [{"guid": "g-s", "name": "Цукор пісок"}]}, None)
    xlsx.refresh_from_db()
    assert entry.stats["items"] == {"linked": 1, "updated": 1, "renamed": 1}
    assert (xlsx.external_id, xlsx.name) == ("g-s", "Цукор пісок")


def test_unmatched_and_link_api(make_client):
    old = IngredientFactory(name="Борошно пшеничне")
    new = IngredientFactory(name="Борошно пшеничне в/г", external_id="g1")
    IngredientFactory(name="Зайве", external_id="g2", kind="PACK")
    c = make_client("TECHNOLOGIST")
    data = c.get("/api/integration/1c/unmatched/").data
    assert data["count"] == 1
    row = data["results"][0]
    assert row["id"] == old.pk and row["candidates"][0]["id"] == new.pk
    assert c.get("/api/integration/1c/unmatched/?search=Зовсім").data["count"] == 0
    from io import BytesIO

    import openpyxl

    res = c.get("/api/integration/1c/unmatched/?format=xlsx")
    rows = list(openpyxl.load_workbook(BytesIO(res.content)).active.iter_rows(values_only=True))
    assert ("Борошно пшеничне", "Сировина") in [r[:2] for r in rows]
    assert any(r[4] == "Борошно пшеничне в/г" for r in rows)  # the closest 1C record next to it
    assert make_client("ECONOMIST").get("/api/integration/1c/log/?format=pdf").content.startswith(b"%PDF")

    assert (
        make_client("ECONOMIST").post("/api/integration/1c/link/", {"ingredient": old.pk, "target": new.pk}).status_code
        == 403
    )
    res = c.post("/api/integration/1c/link/", {"ingredient": old.pk, "target": new.pk})
    assert res.status_code == 200 and res.data["name"] == "Борошно пшеничне в/г"
    assert c.post("/api/integration/1c/link/", {"ingredient": old.pk, "target": new.pk}).status_code == 404


# ---- the technologist's workbook -------------------------------------------------------------------------------


def make_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Тісто"
    rows = [
        ["Тісто пісочне"],
        ["Назва складових", None, "од. вим.", "на 1 од."],
        ["Сировина Борошно пшеничне", None, "Кг ", 0.6, 15, 9],
        ["Сировина Цукор", None, "Кг", "0,25 / 5000", 30],
        ["Сировина Ваніль", None, "Кг", None],
        ["Сировина Сіль", None, "Кг", "так"],
        [None, None, None, 0.85],
        [],
        ["Тістечко «Пісочне» 0,100 на 1шт"],
        ["Назва складових", None, "од. вим.", "на 1 од."],
        ["П/Ф Тісто пісочне", None, "Кг", 0.09],
        ["П/ф Крем масляний", None, "Кг", 0.01],
        ["Витр.мат. Коробка", None, "Шт", 1],
        ["Витр.мат.", None, "Шт", 0],
        ["Сировина Масло"],
        [None, None, None, 0.1],
    ]
    for r in rows:
        ws.append(r)
    lab = wb.create_sheet("Проробки")
    for r in [
        ["Тістечко нове (0,15 кг)"],
        ["Сировина Борошно пшеничне", None, "кг", 0.2],
        ["Тісто пісочне", None, "кг", 0.1],
    ]:
        lab.append(r)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_workbook_blocks_types_and_masses():
    wb = workbook.parse(make_xlsx())
    assert [b.title for b in wb.blocks] == [
        "Тісто пісочне",
        "Тістечко «Пісочне» 0,100 на 1шт",
        "Тістечко нове (0,15 кг)",
    ]
    dough, cake, lab = wb.blocks
    assert [(ln.type, ln.name, ln.qty) for ln in dough.lines] == [
        ("RAW", "Борошно пшеничне", D("0.6")),
        ("RAW", "Цукор", D("0.25")),
    ]
    assert [(ln.type, ln.unit) for ln in cake.lines] == [("SEMI", "kg"), ("SEMI", "kg"), ("PACK", "pcs")]
    assert [ln.type for ln in lab.lines] == ["RAW", "ANY"]
    assert cake.per_piece and cake.piece_mass_g() == D("100.000") and dough.piece_mass_g() is None
    assert lab.lab and lab.piece_mass_g() == D("150.00")
    assert any("Сіль" in w for w in wb.warnings) and any("немає одиниці" in w for w in wb.warnings)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Сировина Борошно", ("RAW", "Борошно")),
        ("Cировина Кориця", ("RAW", "Кориця")),  # Latin C
        ("П/ф Крем", ("SEMI", "Крем")),
        ("Н/Ф Корж", ("SEMI", "Корж")),
        ("Витр.мат.Упаковка", ("PACK", "Упаковка")),
        ("Витр.мат. Плівка", ("PACK", "Плівка")),
        ("Крем заварний", ("ANY", "Крем заварний")),
        ("Сырьё Масло вершкове", ("RAW", "Масло вершкове")),
        ("Сироп для просочення", ("ANY", "Сироп для просочення")),  # «Сироп» is not the raw-material word
        ("Сыр Маскарпоне", ("ANY", "Сыр Маскарпоне")),
    ],
)
def test_split_type(text, expected):
    assert workbook.split_type(text) == expected


def test_to_decimal():
    assert workbook.to_decimal("0,7 / 18000") == D("0.7")
    assert workbook.to_decimal(2) == D("2")
    assert (
        workbook.to_decimal("текст") is None and workbook.to_decimal(None) is None and workbook.to_decimal(True) is None
    )


def test_import_workbook_is_stable_and_creates_drafts_and_stubs():
    user = UserFactory()
    dry = services.import_workbook(make_xlsx(), user, dry_run=True)
    assert dry.status == "DRY_RUN" and not Recipe.objects.exists()

    entry = services.import_workbook(make_xlsx(), user, filename="file.xlsx")
    assert entry.source == "XLSX" and entry.status == "PARTIAL"
    assert entry.stats["recipes"] == {"errors": 2, "created": 3, "stubs": 1, "drafts": 3, "blocks": 3}
    dough = Recipe.objects.get(name="Тісто пісочне")
    cake = Recipe.objects.get(name__startswith="Тістечко «Пісочне»")
    stub = Recipe.objects.get(name="Крем масляний")
    lab = Recipe.objects.get(scope="LAB")
    assert dough.kind == "SEMI" and cake.kind == "PRODUCT" and stub.kind == "SEMI" and not stub.versions.exists()
    assert cake.piece_mass_g == D("100.000") and cake.versions.get().yield_g == D("100.000")
    assert dough.versions.get().yield_g == D("1000.000") and lab.status == "DEVELOPMENT"
    assert lab.versions.get().lines.get(type="SEMI").semi == dough  # «Тісто пісочне» without a prefix
    flour = Ingredient.objects.get(name="Борошно пшеничне")
    assert flour.needs_review and flour.external_id == "" and RecipeLine.objects.filter(ingredient=flour).count() == 2
    assert IngredientAlias.objects.get(ingredient=flour).source == "XLSX"
    assert not Price.objects.exists()  # prices come from 1C only

    again = services.import_workbook(make_xlsx(), user)
    assert again.stats["recipes"]["unchanged"] == 3 and Recipe.objects.count() == 4


def test_import_workbook_rejects_garbage_and_api(make_client):
    with pytest.raises(DomainError, match="xlsx"):
        services.import_workbook(b"not a zip", None)
    c = make_client("HEAD_TECHNOLOGIST")
    f = SimpleUploadedFile("t.xlsx", make_xlsx(), content_type=XLSX)
    res = c.post("/api/integration/1c/workbook/?dry_run=1", {"file": f}, format="multipart")
    assert res.status_code == 201 and res.data["source_title"] == "Файл технолога (xlsx)"
    assert c.post("/api/integration/1c/workbook/", {}, format="multipart").status_code == 400
    f = SimpleUploadedFile("t.xlsx", make_xlsx(), content_type=XLSX)
    assert make_client("TECHNOLOGIST").post("/api/integration/1c/workbook/", {"file": f}).status_code == 403


def test_sample_package_from_docs_imports_cleanly():
    """docs/1c/sample-package.json — тестовий пакет для перевірки обміну на справжній програмі."""
    from pathlib import Path

    raw = (Path(__file__).resolve().parents[2] / "docs" / "1c" / "sample-package.json").read_bytes()
    entry = services.run_import(services.parse(raw), None)
    assert entry.status == "OK", entry.errors
    cake = Recipe.objects.get(external_id="demo-cake")
    assert cake.kind == "PRODUCT" and cake.actual_price == D("35.0000") and cake.versions.count() == 1
    assert Recipe.objects.get(external_id="demo-biscuit").kind == "SEMI"
    assert cake.shelf_life_hours == 72 and cake.brand == "Пирожные Классик"
    assert cake.monthly_output.count() == 2


def test_ingredients_linked_filter(make_client):
    IngredientFactory(name="Без GUID")
    IngredientFactory(name="З 1С", external_id="g1", code_1c="00-7")
    c = make_client("VIEWER")
    assert [i["name"] for i in c.get("/api/ingredients/?linked=1").data["results"]] == ["З 1С"]
    assert [i["name"] for i in c.get("/api/ingredients/?linked=0").data["results"]] == ["Без GUID"]
    assert c.get("/api/ingredients/?search=00-7").data["count"] == 1


def test_ingredients_missing_filter_matches_desk_counters(make_client):
    # the same conditions as `no_price` / `no_nutrition` of /api/counters/ (apps/core/async_views.py)
    priced = PriceFactory(ingredient=IngredientFactory(name="З ціною", protein=D("1"))).ingredient
    IngredientFactory(name="Без ціни")
    IngredientFactory(name="Коробка", kind="PACK")  # packaging is not counted on the desk
    c = make_client("VIEWER")
    names = lambda q: sorted(i["name"] for i in c.get(f"/api/ingredients/?missing={q}").data["results"])  # noqa: E731
    assert names("price") == ["Без ціни"]
    assert names("nutrition") == ["Без ціни"]
    assert priced.name not in names("nutrition")


def test_xlsx_xml_is_parsed_through_defusedxml():
    from openpyxl.xml import DEFUSEDXML

    assert DEFUSEDXML is True


# ---- norm from the 1C register «Нормативы по ТМЦ» -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("qty", "coef", "formula", "defect", "gross", "waste"),
    [
        (D("0.4"), None, None, None, D("0.4"), None),  # old packages: the quantity as is
        (D("10"), D("25"), None, None, D("0.4"), None),  # Кво / Коэффициент
        (D("10"), D("0"), None, D("0"), D("10"), D("0")),  # coefficient 0 → Кво
        (D("10"), D("25"), D("0.5"), None, D("0.5"), None),  # the formula computed in 1C wins
        (D("1"), None, None, D("25"), D("1.25"), D("20")),  # defect on top; net stays equal to the norm
    ],
)
def test_onec_norm_follows_onec_rules(qty, coef, formula, defect, gross, waste):
    from apps.recipes.calc import onec_norm, pct

    g, w = onec_norm(qty, coef, formula, defect)
    assert g == gross and w == waste
    if w is not None:
        assert g - pct(g, w) == (formula if formula is not None else qty / coef if coef else qty)


def test_norm_lines_use_coefficient_and_defect_pct():
    data = package()
    biscuit = next(n for n in data["norms"] if n["product_guid"] == "g-biscuit")
    biscuit["lines"] = [
        {"item_guid": "g-flour", "qty": "10", "coefficient": "25", "waste_pct": "25"},
        {"item_guid": "g-egg", "qty": "1", "coefficient": "0", "formula_qty": "0,5"},
    ]
    services.run_import(data, UserFactory())
    lines = {
        ln.ingredient.external_id: ln for ln in RecipeLine.objects.filter(version__recipe__external_id="g-biscuit")
    }
    assert lines["g-flour"].qty == D("500.000") and lines["g-flour"].waste_pct == D("20.0000")  # 0.4 kg × 1.25
    assert lines["g-egg"].qty == D("500.000") and lines["g-egg"].waste_pct is None


def test_norms_sent_in_parts_find_a_semi_from_a_later_package(settings):
    settings.ONEC_PUSH_TOKEN = TOKEN
    full = package()
    cake = next(n for n in full["norms"] if n["product_guid"] == "g-cake")
    biscuit = next(n for n in full["norms"] if n["product_guid"] == "g-biscuit")
    head = {"format": "cakeerp-1c/1", "base": "TEST_BASE"}
    names = [{"product_guid": n["product_guid"], "product_name": n["product_name"]} for n in (cake, biscuit)]
    for n, body in enumerate(
        [{"items": full["items"]}, {"norm_products": names}, {"norms": [cake]}, {"norms": [biscuit]}], 1
    ):
        assert push({**head, "package_id": f"part-{n}", **body}).status_code == 201
    logs = {e.package_id: e.stats for e in ExchangeLog.objects.all()}
    assert logs["part-2"]["norms"] == {"recipes_created": 2}
    assert logs["part-3"]["norms"] == {"drafts": 1} and logs["part-4"]["norms"] == {"drafts": 1}
    assert Recipe.objects.get(external_id="g-biscuit").kind == "SEMI"


def test_1c_common_module_is_the_processing_without_its_launch_block():
    """The scheduled job's common module is pasted into the Configurator: it must not drift from the processing."""
    docs = Path(__file__).resolve().parents[2] / "docs" / "1c"
    processing = (docs / "CakeTechExchange.bsl").read_text(encoding="utf-8")
    module = (docs / "CakeTechExchangeModule.bsl").read_text(encoding="utf-8")
    assert module == processing.split("// >>> EPF")[0].rstrip() + "\n"
    assert "RunExchange()" in processing.split("// >>> EPF")[1]
