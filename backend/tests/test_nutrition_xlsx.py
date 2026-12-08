"""Bulk filling of nutrition, dry matter, composition and allergens of raw materials through an xlsx template."""

import io
from decimal import Decimal as D

import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.catalog.models import Ingredient
from apps.core.models import AuditLog

from .factories import IngredientFactory

pytestmark = pytest.mark.django_db
URL = "/api/ingredients/"


def _book(resp):
    return openpyxl.load_workbook(io.BytesIO(resp.content))


def _upload(c, wb, dry_run=False):
    buf = io.BytesIO()
    wb.save(buf)
    f = SimpleUploadedFile("kbzhv.xlsx", buf.getvalue())
    return c.post(f"{URL}nutrition-import/" + ("?dry_run=1" if dry_run else ""), {"file": f}, format="multipart")


def test_template_lists_raw_materials_and_can_skip_filled_ones(make_client):
    flour = IngredientFactory(name="Борошно", protein=D("10.3"), fat=D("1.1"), carbs=D("70"), dry_matter_pct=D("86"),
                              allergens=["GLUTEN"])  # fmt: skip
    IngredientFactory(name="Цукор")
    IngredientFactory(name="Коробка", kind="PACK")
    c = make_client("VIEWER")
    resp = c.get(f"{URL}nutrition-template/")
    assert resp.status_code == 200 and resp["Content-Type"].endswith("spreadsheetml.sheet")
    ws = _book(resp)["Сировина"]
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][:6] == ("ID", "Код 1С", "Найменування", "Група 1С", "Од.", "Білки, г/100 г")
    assert [r[2] for r in rows[1:]] == ["Борошно", "Цукор"]  # packaging is not listed
    assert rows[1][0] == flour.pk and rows[1][5] == 10.3 and rows[1][-1] == "Злаки з глютеном"
    missing = _book(c.get(f"{URL}nutrition-template/?missing=1"))["Сировина"]
    assert [r[2] for r in missing.iter_rows(min_row=2, values_only=True)] == ["Цукор"]


def test_import_fills_only_filled_cells_and_reports_bad_rows(make_client):
    sugar = IngredientFactory(name="Цукор", composition="старий склад")
    milk = IngredientFactory(name="Молоко сухе")
    eggs = IngredientFactory(name="Меланж", protein=D("12"))
    c = make_client("TECHNOLOGIST")
    wb = _book(c.get(f"{URL}nutrition-template/"))
    ws = wb["Сировина"]
    head = [x.value for x in ws[1]]
    col = {t: i + 1 for i, t in enumerate(head)}
    row = {ws.cell(r, 1).value: r for r in range(2, ws.max_row + 1)}
    put = lambda ing, title, v: ws.cell(row[ing.pk], col[title], v)  # noqa: E731
    put(sugar, "Вуглеводи, г/100 г", "99,8")
    put(sugar, "Сухі речовини, %", 99.85)
    put(sugar, "Цукор, %", 99.8)
    put(sugar, "Алергени", "немає")
    put(milk, "Білки, г/100 г", 26)
    put(milk, "Алергени", "Молоко (лактоза), eggs")
    put(eggs, "Жири, г/100 г", 95)  # 12 + 95 > 100 g
    ws.cell(ws.max_row + 1, 1, 999999)
    ws.cell(ws.max_row, col["Білки, г/100 г"], 1)

    dry = _upload(c, wb, dry_run=True).data
    assert dry["updated"] == 2 and dry["dry_run"] is True
    assert Ingredient.objects.get(pk=sugar.pk).carbs is None  # nothing saved on a check

    res = _upload(c, wb).data
    assert (res["rows"], res["updated"], res["unchanged"]) == (4, 2, 0)
    assert len(res["issues"]) == 2
    assert "більше 100 г" in res["issues"][0] and "999999" in res["issues"][1]
    sugar.refresh_from_db()
    assert (sugar.carbs, sugar.dry_matter_pct, sugar.sugar_pct) == (D("99.800"), D("99.8500"), D("99.8000"))
    assert sugar.composition == "старий склад"  # an empty cell keeps the value
    assert sugar.allergens == [] and sugar.allergens_verified
    milk.refresh_from_db()
    assert milk.protein == D("26") and milk.allergens == ["MILK", "EGGS"]
    assert Ingredient.objects.get(pk=eggs.pk).fat is None  # the bad row is skipped as a whole
    log = AuditLog.objects.filter(entity="catalog.ingredient", entity_id=milk.pk).get()
    assert log.after["protein"] == "26.000" and log.before["protein"] is None
    # the same file again: nothing changes
    assert _upload(c, wb).data["unchanged"] == 2


def test_import_validates_values_and_permissions(make_client):
    sugar = IngredientFactory(name="Цукор")
    c = make_client("TECHNOLOGIST")
    wb = _book(c.get(f"{URL}nutrition-template/"))
    ws = wb["Сировина"]
    ws.cell(2, 6, "багато")
    ws.cell(2, 11, 50)
    ws.cell(2, 12, 60)  # sugar above dry matter
    errors = _upload(c, wb).data["issues"]
    assert errors == ["Рядок 2: «Білки, г/100 г»: не число «багато»"]
    ws.cell(2, 6).value = None
    assert "більший за сухі речовини" in _upload(c, wb).data["issues"][0]
    ws.cell(2, 12, 40)
    ws.cell(2, 16, "Шоколад")
    assert "невідомий алерген «Шоколад»" in _upload(c, wb).data["issues"][0]
    assert make_client("VIEWER").post(f"{URL}nutrition-import/", {}, format="multipart").status_code == 403
    assert c.post(f"{URL}nutrition-import/", {}, format="multipart").status_code == 400
    bad = SimpleUploadedFile("x.xlsx", b"not a workbook")
    assert c.post(f"{URL}nutrition-import/", {"file": bad}, format="multipart").status_code == 400
    empty = openpyxl.Workbook()
    empty.active.append(["Найменування"])
    assert _upload(c, empty).status_code == 400
    assert Ingredient.objects.get(pk=sugar.pk).protein is None
