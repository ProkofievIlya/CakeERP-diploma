"""Вивантаження списків і звітів у PDF і Excel (`?format=pdf|xlsx`, apps/core/export.py)."""

from datetime import date
from decimal import Decimal as D
from io import BytesIO

import openpyxl
import pytest

from apps.core import export
from apps.core.export import Col, Report, Section

from .factories import IngredientFactory, PriceFactory, RecipeFactory


def _rows(content: bytes) -> list[tuple]:
    ws = openpyxl.load_workbook(BytesIO(content)).active
    return list(ws.iter_rows(values_only=True))


def _table(rows: list[tuple], first_header: str) -> list[tuple]:
    """Рядки таблиці під шапкою, що починається з `first_header` (до порожнього рядка)."""
    start = next(i for i, r in enumerate(rows) if r[0] == first_header)
    out = []
    for r in rows[start + 1 :]:
        if all(v is None for v in r):
            break
        out.append(r)
    return out


def test_values_for_cells_and_pdf_text():
    """Числа — числами, дати — датами, невідоме — порожньо (а не нуль); у PDF — кома й пробіли між тисячами."""
    assert export.cell("1234.50", "money") == 1234.5
    assert export.cell("7", "int") == 7
    assert export.cell(None, "money") == ""
    assert export.cell("2026-12-08", "date") == date(2026, 12, 8)
    assert export.cell(["a", "b"], "text") == "a, b"
    assert export.text("1234.5", "money") == "1 234,50"
    assert export.text("12.25", "pct") == "12,2"
    assert export.text("2026-12-08", "date") == "08.12.2026"
    assert export.text(None, "money") == ""


def test_report_writers_produce_valid_files():
    """Довільний звіт: xlsx з заголовком, підписами й таблицею; PDF з кирилицею."""
    report = Report(
        title="Звіт",
        filename="zvit",
        meta=[("Пошук", "торт")],
        sections=[
            Section(
                cols=[Col("name", "Найменування"), Col("price", "Ціна, ₴", "money")],
                rows=[{"name": "Торт «Київський»", "price": "512.40"}, {"name": "Без ціни", "price": None}],
                warn=lambda r: r["price"] is None,
            )
        ],
    )
    rows = _rows(export.to_xlsx(report))
    assert rows[0][0] == "Звіт" and rows[1][:2] == ("Пошук", "торт")
    assert _table(rows, "Найменування") == [("Торт «Київський»", 512.4), ("Без ціни", None)]
    pdf = export.to_pdf(report)
    assert pdf.startswith(b"%PDF")


def test_disposition_keeps_ukrainian_name():
    value = export.disposition("калькуляції.xlsx")
    assert 'filename="' in value and "filename*=UTF-8''%D0%BA" in value


@pytest.mark.django_db
def test_list_in_excel_has_every_row_not_one_page(make_client):
    """Файл — увесь відфільтрований список, а не одна сторінка API; підписи фільтрів — людською мовою."""
    for i in range(55):
        IngredientFactory(name=f"Борошно {i:02}")
    IngredientFactory(name="Цукор")
    c = make_client("TECHNOLOGIST")
    assert c.get("/api/ingredients/?search=Борошно").data["count"] == 55
    res = c.get("/api/ingredients/?search=Борошно&kind=RAW&format=xlsx")
    assert res.status_code == 200
    assert res["Content-Type"] == export.XLSX and "syrovyna-" in res["Content-Disposition"]
    rows = _rows(res.content)
    assert ("Пошук", "Борошно") in [r[:2] for r in rows] and ("Вид", "Сировина") in [r[:2] for r in rows]
    assert len(_table(rows, "Найменування")) == 55


@pytest.mark.django_db
def test_list_in_pdf(make_client):
    RecipeFactory(name="Еклер")
    res = make_client("VIEWER").get("/api/recipes/?format=pdf")
    assert res.status_code == 200 and res["Content-Type"] == export.PDF
    assert res.content.startswith(b"%PDF") and "retseptury-" in res["Content-Disposition"]


@pytest.mark.django_db
def test_file_keeps_role_rules(make_client):
    """Файл не обходить права: без права — 403 JSON з текстом; ціни ролі без цін не потрапляють у файл."""
    sugar = IngredientFactory(name="Цукор")
    PriceFactory(ingredient=sugar, price=D("40"))
    denied = make_client("PRODUCTION").get("/api/recipes/costing/?format=xlsx")
    assert denied.status_code == 403 and denied["Content-Type"].startswith("application/json")
    assert "detail" in denied.json()
    assert make_client("TECHNOLOGIST").get("/api/users/?format=pdf").status_code == 403
    row = _table(_rows(make_client("PRODUCTION").get("/api/ingredients/?format=xlsx").content), "Найменування")[0]
    assert row[0] == "Цукор" and row[4] is None
    row = _table(_rows(make_client("ECONOMIST").get("/api/ingredients/?format=xlsx").content), "Найменування")[0]
    assert row[4] == 40.0


@pytest.mark.django_db
def test_other_actions_do_not_accept_files(make_client):
    """Формат файлу — лише там, де оголошено вивантаження: картка рецептури лишається JSON."""
    rec = RecipeFactory(name="Еклер")
    assert make_client("VIEWER").get(f"/api/recipes/{rec.pk}/?format=xlsx").status_code == 404


@pytest.mark.django_db
def test_audit_and_users_lists(make_client):
    admin = make_client("ADMIN")
    admin.post("/api/ingredients/", {"name": "Какао", "kind": "RAW", "unit": "kg"}, format="json")
    rows = _rows(admin.get("/api/audit/?format=xlsx").content)
    assert _table(rows, "Коли")
    users = _table(_rows(admin.get("/api/users/?format=xlsx").content), "ПІБ")
    assert users and users[0][2] == "Адміністратор"


@pytest.mark.django_db
def test_english_interface_gets_english_headers(make_client):
    IngredientFactory(name="Цукор")
    res = make_client("TECHNOLOGIST").get("/api/ingredients/?format=xlsx", HTTP_ACCEPT_LANGUAGE="en")
    rows = _rows(res.content)
    assert rows[0][0] == "Raw material"
    assert _table(rows, "Name")[0][0] == "Цукор"  # stored data stays as it is
