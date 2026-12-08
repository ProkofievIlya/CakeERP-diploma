"""Costing cards «for signature» (xls/xlsx): one sheet = one SKU, semi-product breakdowns, price remarks."""

from decimal import Decimal as D
from io import BytesIO
from pathlib import Path

import openpyxl
import pytest

from apps.integration_1c import services, signoff, workbook
from apps.recipes.models import Recipe

from .factories import UserFactory

pytestmark = pytest.mark.django_db
FIXTURE_XLS = Path(__file__).parent / "fixtures" / "signoff.xls"


def card(
    title: str,
    ean: str,
    label: str | None,
    product: list[list],
    semis: list[tuple[str, list[list], float]],
) -> list[list]:
    """Rows of one sheet laid out like the technologist's card (columns A..G)."""
    rows: list[list] = [
        [],
        [None, 'ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ "ДЕМО"'],
        [],
        [None, "Розроблено: ", None, None, "Затверджено: "],
        [None, "Технолог Демо", None, None, "1 грудня 2026року"],
        [],
        ["              Технологічна карта № 1"],
        [],
        [None, f"Найменування продукції       {title}"],
        [None, "Одиниця виміру", "Шт       "],
        [None, "Штрих код", ean, None, label],
        [],
        [None, "Готова продукція"],
        [None, "Склад (Калькуляції:)"],
        [None, "Найменування складових", None, "од. виміру", "на 1 одиницю", "ціна ", "собівартісь"],
        *product,
        [None, "Вартість  разом", None, None, None, None, 10],
    ]
    for name, lines, out in semis:
        rows += [
            [None, "Напівфабрикат"],
            [None, "Найменування напівфабрикату:", name],
            [None, "Одиниця виміру:", "Кг       "],
            [None, "Склад (Калькуляції:)", None, None, "на 1 одиницю"],
            [None, "Найменування складових", None, "од. виміру"],
            *lines,
            [None, None, None, "Кг       "],
            [None, "Ітого:", None, "Кг       ", sum(x[4] for x in lines)],
            [None, "Вихід:", None, "Кг       ", out],
        ]
    return [*rows, [], [None, "Узгоджено "], [None, "Технолог Демо", None, None, "підпис"]]


DOUGH = (
    "П/ф Тісто для заварного",
    [
        [None, "Сировина Олія рослинна", None, "Кг", 0.265],
        [None, "Сировина Борошно пшеничне в/г", None, "Кг", 0.478],
        [None, "Сіль кухонна", None, "Кг", 0.011],
        [None, "Сировина Вода питна", None, "Кг", 0.885],
    ],
    1.0,
)
CREAM = ("Крем на еклери (Іриска)", [[None, "Сировина Маргарин для тортів", None, "Кг", 0.18]], 1.0)
CREAM_OTHER = ("Крем на еклери (Іриска)", [[None, "Сирвина Маргарин для тортів", None, "Кг", 0.2]], 1.0)
SYRUP = ("Сироп  №44", [[None, "Сировина Цукор", None, "Кг", 0.51], [None, "Вода питна", None, "Кг", 0.51]], 1.0)


def make_signoff() -> list[tuple[str, list[list]]]:
    return [
        (
            "Проф 125г Мережа А",
            card(
                'тістечко "Профітролі зі згущеним молоком"    125г',
                4823000000011,
                "Мережа А",
                [
                    [None, " П/Ф Тісто заварне", None, "Кг        ", 0.04, 50, 2.0],
                    [None, "Н/Ф Крем  на еклери (Іриска)", None, "Кг", 0.1, 90, 9.0],
                    [],
                    [None, "Расх. мат. Блістер Лоток круглий", None, "шт", 1, 2.5, 2.5],
                    [None, "Контейнер ПЕТ 200*130*55мм", None, "шт", 0.005, 4.2, 4.2],
                    [None, "Расх. мат. Газ запайка", None, 0, 0],
                    [None, "Витрат. мат. Етикетка Профітролі", None, "шт", 1],
                ],
                [CREAM, DOUGH],
            ),
        ),
        (
            "Проф 1кг ОПТ",
            card(
                'тістечко "Профітролі"  1,0кг',
                "4823000000011",
                "ОПТ",
                [
                    [None, "П/Ф Тісто заварне", None, "Кг", 0.31, 60, 18.6],
                    [None, "Н/Ф Крем на эклери Іриска", None, "Кг", 0.72, 90, 64.8],
                    [None, "Сіроп для промочки №44", None, "Кг", 0.05, 12, 0.6],
                    [None, "Н/Ф Корж невідомий", None, "Кг", 0.1, 35, 3.5],
                    [],
                    [None, "Стрічка кондитерська", None, "м.п.", 0.84, 2, 1.68],
                ],
                [DOUGH, CREAM_OTHER],
            ),
        ),
        (
            "Торт ДЕМО",
            card(
                "Торт Карамель ДЕМО 650",
                "4820000000022",
                None,
                [[None, "Н/Ф Сироп №44", None, "Кг", 0.07, 15, 1.05]],
                [SYRUP],
            ),
        ),
    ]


def to_xlsx(sheets: list[tuple[str, list[list]]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def blocks(raw: bytes) -> tuple[dict[str, workbook.Block], list[str]]:
    wb = workbook.parse(raw)
    return {b.title: b for b in wb.blocks}, wb.warnings


def test_parse_signoff_products_semis_and_packaging():
    by_title, warnings = blocks(to_xlsx(make_signoff()))
    assert list(by_title) == [
        'тістечко "Профітролі зі згущеним молоком" 125г (Мережа А)',
        'тістечко "Профітролі" 1,0кг (ОПТ)',
        "Торт Карамель ДЕМО 650",
        "Крем на еклери (Іриска)",
        "Тісто для заварного",
        "Крем на еклери (Іриска) (варіант 2)",
        "Сироп №44",
    ]
    moncake = by_title['тістечко "Профітролі зі згущеним молоком" 125г (Мережа А)']
    assert moncake.kind == "PRODUCT" and moncake.per_piece and moncake.mass_g == D("125")
    assert moncake.ean == "4823000000011" and moncake.label == "Мережа А"
    assert [(ln.type, ln.name, ln.unit, ln.qty) for ln in moncake.lines] == [
        ("SEMI", "Тісто заварне", "kg", D("0.04")),
        ("SEMI", "Крем на еклери (Іриска)", "kg", D("0.1")),
        ("PACK", "Блістер Лоток круглий", "pcs", D("1")),
        ("PACK", "Контейнер ПЕТ 200*130*55мм", "pcs", D("0.005")),
        ("PACK", "Етикетка Профітролі", "pcs", D("1")),
    ]
    dough = by_title["Тісто для заварного"]
    cream = by_title["Крем на еклери (Іриска)"]
    assert moncake.lines[0].ref is dough and moncake.lines[1].ref is cream
    assert dough.kind == "SEMI" and dough.yield_g == D("1000.000")
    assert [ln.type for ln in dough.lines] == ["RAW", "RAW", "ANY", "RAW"]  # «Сіль кухонна» without a prefix

    opt = by_title['тістечко "Профітролі" 1,0кг (ОПТ)']
    assert opt.mass_g == D("1000.0")
    assert opt.lines[0].ref is dough  # the same composition on another sheet: one block
    assert opt.lines[1].ref is by_title["Крем на еклери (Іриска) (варіант 2)"]
    assert opt.lines[1].ref.lines[0].type == "RAW"  # the typo «Сирвина»
    assert opt.lines[2].ref is by_title["Сироп №44"]  # «Сіроп для промочки №44» from another card, by the number
    assert opt.lines[3].ref is None  # not broken down anywhere: a stub
    assert opt.lines[4].type == "PACK" and opt.lines[4].unit == "pcs"  # «м.п.» of the ribbon
    vibe = by_title["Торт Карамель ДЕМО 650"]
    assert vibe.mass_g == D("650") and vibe.label == "" and vibe.lines[0].ref is by_title["Сироп №44"]

    text = "\n".join(warnings)
    assert "Проф 125г Мережа А!20: «Контейнер ПЕТ 200*130*55мм» — сума 4,2 ≠ норма 0,005 × ціна 4,2" in text
    assert "«Етикетка Профітролі» — у файлі немає ціни" in text
    assert "Газ запайка" not in text  # zero norm: not a remark
    assert "НФ «Крем на еклери (Іриска)» має інший склад" in text
    assert "Штрихкод 4823000000011 стоїть на кількох аркушах" in text
    assert "Ціна НФ «Тісто заварне» різна в картках: 50 («Проф 125г Мережа А»); 60 («Проф 1кг ОПТ»)" in text
    assert "НФ «Корж невідомий» не розписано в жодній картці" in text


def test_old_xls_reads_like_xlsx():
    """tests/fixtures/signoff.xls is make_signoff() saved by LibreOffice as Excel 97–2003."""
    raw = FIXTURE_XLS.read_bytes()
    assert raw[:4] == workbook.OLE_MAGIC
    xls, xls_warnings = blocks(raw)
    xlsx, xlsx_warnings = blocks(to_xlsx(make_signoff()))
    assert list(xls) == list(xlsx) and xls_warnings == xlsx_warnings
    product = xls['тістечко "Профітролі зі згущеним молоком" 125г (Мережа А)']
    assert product.ean == "4823000000011"  # a number cell in xls comes as 4823000000011.0


@pytest.mark.parametrize(
    ("title", "grams"),
    [
        ("Профітролі 125г", D("125")),
        ('Торт "Вишневий з вишнею" 0,350г', D("350.000")),
        ("Торт 1,0кг ОПТ", D("1000.0")),
        ("Торт Карамель ДЕМО 650", D("650")),
        ("Торт Чізкейк карамельний 1,2 ОПТ", D("1200.0")),
        ("торт Вишневий BOSS700", D("700")),
        ("Сироп №44", None),
        ("Торт без маси", None),
    ],
)
def test_mass_from_title(title, grams):
    assert signoff.mass_from_title(title) == grams


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Расх. мат. Блістер", ("PACK", "Блістер")),
        ("Витрат. Мат. Етикетка", ("PACK", "Етикетка")),
        ("Сирвина Крем кондитерський", ("RAW", "Крем кондитерський")),
    ],
)
def test_split_type_signoff_spellings(text, expected):
    assert workbook.split_type(text) == expected


def test_import_signoff_creates_skus_and_shared_semis():
    user = UserFactory()
    raw = to_xlsx(make_signoff())
    entry = services.import_workbook(raw, user, filename="Калькуляція_НА ПІДПИС.xlsx")
    assert entry.status == "PARTIAL"  # the remarks about the file
    assert entry.stats["recipes"]["drafts"] == 7 and entry.stats["recipes"]["stubs"] == 1

    moncake = Recipe.objects.get(name__endswith="(Мережа А)")
    assert moncake.kind == "PRODUCT" and moncake.ean == "4823000000011" and moncake.variant_label == "Мережа А"
    assert moncake.piece_mass_g == D("125.000")
    version = moncake.versions.get()
    assert version.yield_g == D("125.000")
    dough = Recipe.objects.get(name="Тісто для заварного")
    assert dough.kind == "SEMI" and dough.versions.get().yield_g == D("1000.000")
    assert version.lines.get(semi=dough).qty == D("40.000")
    opt = Recipe.objects.get(name__endswith="(ОПТ)")
    assert opt.versions.get().lines.get(semi=dough).qty == D("310.000")
    assert Recipe.objects.filter(name="Тісто для заварного").count() == 1
    assert Recipe.objects.get(name="Корж невідомий").versions.count() == 0

    again = services.import_workbook(raw, user)
    assert again.stats["recipes"]["unchanged"] == 7 and Recipe.objects.count() == 8


def test_signoff_keeps_manual_ean_and_label():
    services.import_workbook(to_xlsx(make_signoff()), None)
    rec = Recipe.objects.get(name__endswith="(Мережа А)")
    rec.ean, rec.variant_label = "4820000000999", "Своя"
    rec.save()
    services.import_workbook(to_xlsx(make_signoff()), None)
    rec.refresh_from_db()
    assert rec.ean == "4820000000999" and rec.variant_label == "Своя"


# ---- comparing a file with the program ------------------------------------------------------------------------


def test_diff_items_added_removed_changed_and_merged_repeats():
    from apps.integration_1c.compare import Item, diff_items

    flour, sugar, box = ("ING", 1), ("ING", 2), ("ING", 3)
    before = [Item(flour, "RAW", "Борошно", D("500"), "g"), Item(sugar, "RAW", "Цукор", D("100"), "g")]
    after = [
        Item(flour, "RAW", "Борошно в/г", D("250"), "g"),
        Item(flour, "RAW", "Борошно в/г", D("250"), "g"),  # the same item twice: summed
        Item(box, "PACK", "Коробка", D("1"), "pcs"),
    ]
    assert diff_items(before, after) == [
        {"type": "PACK", "name": "Коробка", "unit": "pcs", "before": None, "after": D("1"), "change": "added"},
        {"type": "RAW", "name": "Цукор", "unit": "g", "before": D("100"), "after": None, "change": "removed"},
    ]
    after[0] = Item(flour, "RAW", "Борошно в/г", D("300"), "g")
    assert diff_items(before, after)[0] == {
        "type": "RAW", "name": "Борошно в/г", "unit": "g", "before": D("500"), "after": D("550"), "change": "changed",
    }  # fmt: skip


def test_compare_workbook_shows_changes_against_current_version_and_keeps_nothing():
    services.import_workbook(to_xlsx(make_signoff()), None)
    count = Recipe.objects.count()
    same = services.compare_workbook(to_xlsx(make_signoff()), None)
    assert (same["blocks"], same["same"], same["changed"], same["new"]) == (7, 7, 0, 0)

    sheets = make_signoff()
    moncake = sheets[0][1]
    moncake[15] = [None, " П/Ф Тісто заварне", None, "Кг", 0.045, 50, 2.25]  # 40 g → 45 g
    label = [None, "Витрат. мат. Серветки силіконізовані 220мм", None, "шт", 1, 1.2, 1.2]
    moncake[21] = label  # instead of the label
    res = services.compare_workbook(to_xlsx(sheets), None)
    assert Recipe.objects.count() == count and (res["same"], res["changed"], res["new"]) == (6, 1, 0)
    diff = res["recipes"][0]
    assert diff["name"].endswith("(Мережа А)") and diff["status"] == "changed" and diff["version"].startswith("v1")
    assert [(x["change"], x["name"], x["before"], x["after"]) for x in diff["lines"]] == [
        ("changed", "Тісто для заварного", D("40.000"), D("45.000")),
        ("added", "Серветки силіконізовані 220мм", None, D("1.000")),
        ("removed", "Етикетка Профітролі", D("1.000"), None),
    ]
    assert not Recipe.objects.get(pk=diff["recipe_id"]).versions.filter(no=2).exists()


def test_compare_api(make_client):
    from django.core.files.uploadedfile import SimpleUploadedFile

    c = make_client("HEAD_TECHNOLOGIST")
    f = SimpleUploadedFile("k.xls", FIXTURE_XLS.read_bytes(), content_type="application/vnd.ms-excel")
    res = c.post("/api/integration/1c/workbook/compare/", {"file": f}, format="multipart")
    assert res.status_code == 200 and res.data["new"] == 7 and res.data["warnings"]
    assert res.data["recipes"][0]["status"] == "new" and res.data["recipes"][0]["yield_after"] == "125.000"
    assert c.post("/api/integration/1c/workbook/compare/", {}, format="multipart").status_code == 400
    f = SimpleUploadedFile("k.xls", FIXTURE_XLS.read_bytes())
    assert make_client("TECHNOLOGIST").post("/api/integration/1c/workbook/compare/", {"file": f}).status_code == 403
    assert not Recipe.objects.exists()
