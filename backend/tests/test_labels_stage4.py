"""Stage 4: label composition in descending order, EAN check digit, label text, the barcode file check."""

from decimal import Decimal as D
from io import BytesIO

import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.recipes import labels
from apps.recipes.calc import IngredientData, LineInput, RecipeInput, ean_valid, label_composition
from apps.recipes.models import RecipeLine

from .factories import IngredientFactory, RecipeFactory


class R:
    def __init__(self, ingredients, recipes):
        self.i = {x.id: x for x in ingredients}
        self.r = {x.id: x for x in recipes}

    def ingredient(self, id):
        return self.i.get(id)

    def recipe(self, id):
        return self.r.get(id)


def test_label_composition_expands_semis_and_sorts_by_net_mass():
    ing = [
        IngredientData(1, "Борошно", "kg", None, D("1000")),
        IngredientData(2, "Яйця", "pcs", None, D("60"), D("10")),
        IngredientData(3, "Цукор", "kg", None, D("1000")),
        IngredientData(4, "Коробка", "pcs", None, None, kind="PACK"),
    ]
    semi = RecipeInput(
        10, "Бісквіт", D("500"), [LineInput("RAW", D("300"), 1), LineInput("RAW", D("5"), 2, unit="pcs")]
    )
    cake = RecipeInput(
        20,
        "Торт",
        D("700"),
        [LineInput("SEMI", D("500"), semi_id=10), LineInput("RAW", D("280"), 3), LineInput("PACK", D("1"), 4)],
    )
    # flour 300, eggs 5 × 60 = 300 gross → 270 net, sugar 280; packaging is not part of the composition
    assert label_composition(20, R(ing, [semi, cake])) == [(1, D("300")), (3, D("280")), (2, D("270.0"))]


@pytest.mark.parametrize(
    ("code", "ok"),
    [("4006381333932", False), ("4006381333931", True), ("96385074", True), ("40063813339", False), ("abc", False)],
)
def test_ean_check_digit(code, ok):
    assert ean_valid(code) is ok


def _cake():
    flour = IngredientFactory(
        name="Борошно пшеничне в/г ТМ Млин", label_name="борошно пшеничне", allergens=["GLUTEN"],
        allergens_verified=True, protein=D("10"), fat=D("1"), carbs=D("70"),
    )  # fmt: skip
    butter = IngredientFactory(
        name="Масло 82%", label_name="масло вершкове", composition="вершки пастеризовані", allergens=["MILK"],
        allergens_verified=True, protein=D("1"), fat=D("82"), carbs=D("1"),
    )  # fmt: skip
    sugar = IngredientFactory(name="Цукор", label_name="цукор", protein=D("0"), fat=D("0"), carbs=D("100"))
    rec = RecipeFactory(
        name="Печиво пісочне", kind="PRODUCT", piece_mass_g=D("200"), ean="4006381333931",
        storage="при 18 °C", shelf_life_hours=720, may_contain=["NUTS"],
    )  # fmt: skip
    v = rec.versions.create(no=1, status="APPROVED", yield_g=D("1000"))
    for i, (ing, g) in enumerate([(sugar, "300"), (flour, "500"), (butter, "250")], 1):
        RecipeLine.objects.create(version=v, pos=i, type="RAW", ingredient=ing, qty=D(g))
    return rec


@pytest.mark.django_db
def test_label_text_and_endpoint(make_client):
    rec = _cake()
    data = make_client("VIEWER").get(f"/api/recipes/{rec.pk}/label/").data
    assert [p["name"] for p in data["composition"]] == ["борошно пшеничне", "цукор", "масло вершкове"]
    assert data["composition"][0]["share_pct"] == "47.6" and data["ean_valid"] is True and data["mass_g"] == "200"
    assert data["text"].splitlines()[1] == "Склад: БОРОШНО ПШЕНИЧНЕ, цукор, МАСЛО ВЕРШКОВЕ (вершки пастеризовані)."
    assert "Може містити: горіхи." in data["text"] and "Маса нетто: 200 г." in data["text"]
    assert "Термін придатності: 720 год." in data["text"]
    assert any("не підтверджено" in i for i in data["issues"])  # sugar's allergens were not verified
    assert not any(p["name_suggested"] for p in data["composition"])
    assert not any("Назву для етикетки не задано" in i for i in data["issues"])
    cost = make_client("VIEWER").get(f"/api/recipes/{rec.pk}/cost/").data
    assert cost["allergens_unverified"] == ["Цукор"]  # the card says «not confirmed», not «none»


@pytest.mark.django_db
def test_label_without_label_name_takes_the_1c_name_without_packing(make_client):
    rec = _cake()
    sugar = rec.versions.get().lines.get(pos=1).ingredient
    sugar.label_name, sugar.name = "", "Цукор білий кристалічний мішок 50 кг"
    sugar.save()
    data = make_client("VIEWER").get(f"/api/recipes/{rec.pk}/label/").data
    part = next(p for p in data["composition"] if p["ingredient"] == sugar.pk)
    assert part["name"] == "Цукор білий кристалічний" and part["name_suggested"] is True
    assert "мішок" not in data["text"]
    assert any("Назву для етикетки не задано: Цукор білий кристалічний" in i for i in data["issues"])


def _xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.django_db
def test_barcode_file_check(make_client):
    _cake()
    body = _xlsx(
        [
            ["Код", "Товар", "Вага", "Склад"],
            ["4006381333931", "Печиво пісочне", "0,2", "борошно пшеничне, цукор, масло вершкове (вершки)"],
            ["4006381333931", "Печиво пісочне", "250 г", "цукор, борошно пшеничне"],
            ["4006381333932", "Невідомий виріб", "100", "вода, сіль, перець"],
            ["96385074", "Печиво пісочне 200 г", "200", "борошно пшеничне, цукор, масло вершкове (вершки)"],
        ]
    )
    c = make_client("TECHNOLOGIST")
    res = c.post("/api/recipes/label-check/", {"file": SimpleUploadedFile("codes.xlsx", body)}, format="multipart")
    assert res.status_code == 200, res.data
    ok, bad, unknown, by_name = res.data
    assert ok["status"] == "ok" and ok["findings"] == []
    assert bad["status"] == "error"
    assert any("маса 250 г" in x for x in bad["findings"])
    assert any("алергеном: масло вершкове" in x for x in bad["findings"])
    assert any("порядок" in x for x in bad["findings"])
    assert unknown["status"] == "error" and unknown["recipe"] is None
    assert by_name["status"] == "warn" and by_name["recipe_name"] == "Печиво пісочне"
    assert c.post("/api/recipes/label-check/", {}, format="multipart").status_code == 400


@pytest.mark.django_db
def test_barcode_csv_and_columns():
    csv_body = "штрихкод;назва;склад\n4006381333931;Печиво;борошно\n".encode("cp1251")
    rows = labels.read_rows(csv_body, "codes.csv")
    assert [(r.ean, r.name, r.composition) for r in rows] == [("4006381333931", "Печиво", "борошно")]
    with pytest.raises(labels.DomainError, match="штрихкод"):
        labels.read_rows("назва;склад\nПечиво;борошно\n".encode(), "x.csv")
    with pytest.raises(labels.DomainError, match="xlsx"):
        labels.read_rows(b"zip?", "x.xlsx")


@pytest.mark.django_db
def test_label_text_without_full_nutrition_prints_no_zeros(make_client):
    """Неповна харчова цінність: у тексті етикетки — помітна вставка, а не «0 ккал» чи занижена сума."""
    rec = _cake()
    sugar = rec.versions.get().lines.get(pos=1).ingredient
    sugar.protein = None
    sugar.save()
    data = make_client("VIEWER").get(f"/api/recipes/{rec.pk}/label/").data
    assert data["nutrition_complete"] is False
    assert "[не розраховано — заповніть харчову цінність сировини]" in data["text"]
    assert "ккал" not in data["text"]
