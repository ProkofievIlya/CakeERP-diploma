"""Документи технолога в Excel (`?file=xlsx`) поруч із PDF: ті самі дані, числа — числами, без цін для цеху."""

from io import BytesIO

import openpyxl
import pytest

from apps.core.export import XLSX

from .test_costing_stage3 import _recipe as _costed
from .test_trials_stage5 import _recipe as _trial

pytestmark = pytest.mark.django_db


def _cells(res) -> list[tuple]:
    assert res.status_code == 200, res.content[:300]
    assert res["Content-Type"] == XLSX
    return list(openpyxl.load_workbook(BytesIO(res.content)).active.iter_rows(values_only=True))


def _flat(rows: list[tuple]) -> list:
    return [v for r in rows for v in r if v is not None]


def test_costing_card_in_excel(make_client):
    rec = _costed()
    rows = _cells(make_client("ECONOMIST").get(f"/api/recipes/{rec.pk}/costing-card/?file=xlsx"))
    assert rows[0][0] == "Калькуляційна карта"
    sugar = next(r for r in rows if r[1] == "Цукор")
    assert sugar[4] == 1.0 and sugar[5] == 40.0 and sugar[6] == 40.0  # 1 kg × 40 ₴
    assert "Повна собівартість" in _flat(rows)
    assert make_client("PRODUCTION").get(f"/api/recipes/{rec.pk}/costing-card/?file=xlsx").status_code == 403


def test_document_language_is_ukrainian_even_for_english_interface(make_client):
    rec = _costed()
    res = make_client("ECONOMIST").get(f"/api/recipes/{rec.pk}/costing-card/?file=xlsx", HTTP_ACCEPT_LANGUAGE="en")
    assert _cells(res)[0][0] == "Калькуляційна карта"


def test_tech_card_without_prices(make_client):
    rec = _costed()
    rows = _cells(make_client("PRODUCTION").get(f"/api/recipes/{rec.pk}/tech-card/?file=xlsx"))
    flat = _flat(rows)
    assert rows[0][0] == "Технологічна карта" and "Цукор" in flat
    assert "6. Енергетична цінність у 100 г продукту" in flat
    assert not any("₴" in str(v) or "грн" in str(v) for v in flat)


def test_unknown_file_format_is_400(make_client):
    rec = _costed()
    res = make_client("ECONOMIST").get(f"/api/recipes/{rec.pk}/costing-card/?file=docx")
    assert res.status_code == 400 and "file" in res.json()
    assert make_client("ECONOMIST").get(f"/api/recipes/{rec.pk}/costing-card/").content.startswith(b"%PDF")


def test_signoff_line_recipe_and_instruction_in_excel(make_client):
    rec = _costed()
    c = make_client("ECONOMIST")
    assert _cells(c.get(f"/api/recipes/{rec.pk}/signoff-card/?file=xlsx"))[0][0] == "Калькуляція на підпис"
    line = _cells(c.get(f"/api/recipes/{rec.pk}/line-recipe-pdf/?target_kg=2&file=xlsx"))
    assert line[0][0] == "Робоча рецептура" and ("Заміс, кг готового виробу", "2.000") in [r[:2] for r in line]
    ti = _cells(c.get(f"/api/recipes/{rec.pk}/instruction-pdf/?file=xlsx"))
    assert ti[0][0] == "Технологічна інструкція"


def test_trial_compare_and_writeoff_act(make_client):
    rec, _flour, _sugar = _trial()
    c = make_client("TECHNOLOGIST")
    sid = c.post("/api/scenarios/", {"recipe": rec.pk}, format="json").data["id"]
    rows = _cells(c.get(f"/api/scenarios/{sid}/compare/?format=xlsx"))
    flat = _flat(rows)
    assert "Підсумки" in flat and "Склад" in flat and "Собівартість 1 кг, ₴" in flat
    assert ("Рецептура", rec.name) in [r[:2] for r in rows]
    assert c.get(f"/api/scenarios/{sid}/compare/?format=pdf").content.startswith(b"%PDF")
    pk = c.post("/api/writeoffs/", {"recipe": rec.pk, "batch_g": "1000"}, format="json").data["id"]
    act = _cells(c.get(f"/api/writeoffs/{pk}/act/?file=xlsx"))
    assert act[0][0].startswith("Акт списання сировини на проробку") and "Разом" in _flat(act)


def test_recipe_versions_and_output(make_client):
    rec = _costed()
    c = make_client("TECHNOLOGIST")
    rows = _cells(c.get(f"/api/recipe-versions/?recipe={rec.pk}&format=xlsx"))
    assert ("Рецептура", rec.name) in [r[:2] for r in rows] and "Чинна" in _flat(rows)
    assert c.get(f"/api/recipes/{rec.pk}/output/?format=pdf").content.startswith(b"%PDF")
