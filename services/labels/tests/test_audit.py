"""Звірка макета з еталоном через API: розпізнавання, жирний шрифт, рішення перевіряльника, пакет."""

from __future__ import annotations

from typing import Any

from conftest import LABEL_LINES, label_png, needs_ocr, reference_docx, with_word
from fastapi.testclient import TestClient


def _audit(client: TestClient, headers: dict[str, str], layout: bytes, reference: bytes, **form: Any) -> dict[str, Any]:
    response = client.post(
        "/audits",
        headers=headers,
        files={
            "layout": ("торт.png", layout, "image/png"),
            "reference": ("Торт Тестовий.docx", reference, "application/octet-stream"),
        },
        data={k: str(v) for k, v in form.items()},
    )
    assert response.status_code == 202, response.text
    job: dict[str, Any] = response.json()
    assert job["status"] == "done", job["error"]
    return job


@needs_ocr
def test_matching_label_can_go_to_print(client: TestClient, as_user: Any) -> None:
    job = _audit(client, as_user(), label_png(LABEL_LINES), reference_docx(LABEL_LINES))
    result = job["result"]
    assert result["stats"]["matched_tokens"] == result["stats"]["ref_tokens"] > 10
    assert not [i for i in result["issues"] if i["severity"] == "critical"]
    assert result["product"] == "Торт Тестовий"
    roles = {f["role"] for f in job["files"]}
    assert {"layout", "reference", "preview", "protocol", "error_sheet"} <= roles


@needs_ocr
def test_wrong_number_is_a_defect_with_marked_digits(client: TestClient, as_user: Any) -> None:
    job = _audit(client, as_user(), label_png(with_word(LABEL_LINES, "500", "600")), reference_docx(LABEL_LINES))
    assert job["verdict"] == "fail"
    number = next(i for i in job["result"]["issues"] if i["kind"] == "number")
    assert (number["expected"], number["actual"]) == ("500", "600")
    assert number["severity"] == "critical" and number["bbox"]
    # підсвічено саме цифру, що розійшлася
    assert ["5", True] in number["expected_diff"] and ["6", True] in number["actual_diff"]
    assert number["decidable"] is False


@needs_ocr
def test_allergen_printed_regular_is_a_bold_defect(client: TestClient, as_user: Any) -> None:
    regular = [[(w, False if w == "молоко" else b) for w, b in line] for line in LABEL_LINES]
    job = _audit(client, as_user(), label_png(regular), reference_docx(LABEL_LINES))
    bold = [i for i in job["result"]["issues"] if i["kind"] == "bold"]
    assert any(i["expected"].startswith("молоко") and i["severity"] == "critical" for i in bold)


@needs_ocr
def test_check_bold_can_be_switched_off(client: TestClient, as_user: Any) -> None:
    regular = [[(w, False if w == "молоко" else b) for w, b in line] for line in LABEL_LINES]
    job = _audit(client, as_user(), label_png(regular), reference_docx(LABEL_LINES), check_bold="false")
    assert not [i for i in job["result"]["issues"] if i["kind"] == "bold"]


@needs_ocr
def test_recipe_label_from_cakeerp_is_the_reference(client: TestClient, as_user: Any, django: Any) -> None:
    django.labels[7] = {
        "recipe": 7,
        "name": "Торт «Тестовий»",
        "text": "Торт «Тестовий»\nСклад: борошно ПШЕНИЧНЕ, цукор, МОЛОКО сухе.\nМаса нетто: 500 г.",
    }
    composition = "Склад: борошно ПШЕНИЧНЕ, цукор, МОЛОКО сухе."
    lines = [
        LABEL_LINES[0],
        [(w, w.isupper() and len(w) > 2) for w in composition.split()],
        [("Маса", False), ("нетто:", False), ("500", False), ("г.", False)],
    ]
    response = client.post(
        "/audits",
        headers=as_user(),
        files={"layout": ("торт.png", label_png(lines), "image/png")},
        data={"recipe_id": "7"},
    )
    job = response.json()
    assert response.status_code == 202 and job["status"] == "done", job["error"]
    assert job["recipe_id"] == 7 and job["options"]["recipe_name"] == "Торт «Тестовий»"
    reference = next(f for f in job["files"] if f["role"] == "reference")
    assert reference["name"] == "Торт «Тестовий».html"
    bold = {t["text"] for p in job["result"]["reference"] for t in p["tokens"] if t["bold"]}
    assert {"ПШЕНИЧНЕ,", "МОЛОКО"} <= bold or {"ПШЕНИЧНЕ", "МОЛОКО"} <= bold
    assert not [i for i in job["result"]["issues"] if i["severity"] == "critical"]
    listed = client.get("/jobs?recipe_id=7", headers=as_user()).json()
    assert listed["count"] == 1


def test_recipe_without_label_is_404(client: TestClient, as_user: Any) -> None:
    response = client.post(
        "/audits", headers=as_user(), files={"layout": ("торт.png", b"x" * 10, "image/png")}, data={"recipe_id": "99"}
    )
    assert response.status_code == 404


def test_reference_is_required(client: TestClient, as_user: Any) -> None:
    response = client.post("/audits", headers=as_user(), files={"layout": ("торт.png", b"x", "image/png")})
    assert response.status_code == 400
    assert "еталон" in response.json()["detail"]


@needs_ocr
def test_batch_pairs_files_by_name(client: TestClient, as_user: Any) -> None:
    files = [
        ("files", ("Торт.png", label_png(LABEL_LINES), "image/png")),
        ("files", ("Торт.docx", reference_docx(LABEL_LINES), "application/octet-stream")),
        ("files", ("Тістечко.png", label_png(with_word(LABEL_LINES, "1450", "1405")), "image/png")),
        ("files", ("Тістечко.docx", reference_docx(LABEL_LINES), "application/octet-stream")),
    ]
    response = client.post("/batches", headers=as_user(), files=files)
    job = response.json()
    assert response.status_code == 202 and job["status"] == "done", job["error"]
    lines = job["result"]["lines"]
    assert [line["name"] for line in lines] == ["Тістечко", "Торт"]  # брак — першим
    assert lines[0]["verdict"] == "fail"
    assert len(job["children"]) == 2
    child = client.get(f"/jobs/{lines[0]['job']}", headers=as_user()).json()
    assert child["parent_id"] == job["id"] and child["kind"] == "audit"
    # пари пакета не засмічують історію
    assert client.get("/jobs", headers=as_user()).json()["count"] == 1


def test_batch_without_pairs_fails_with_reason(client: TestClient, as_user: Any) -> None:
    files = [
        ("files", ("А.png", b"\x89PNG", "image/png")),
        ("files", ("Б.docx", reference_docx(LABEL_LINES), "application/octet-stream")),
    ]
    job = client.post("/batches", headers=as_user(), files=files).json()
    assert job["status"] == "failed"
    assert "пари" in job["error"]


def test_batch_limits(client: TestClient, as_user: Any) -> None:
    one = [("files", ("А.png", b"1", "image/png"))]
    assert client.post("/batches", headers=as_user(), files=one).status_code == 400
    twice = [("files", ("А.png", b"1", "image/png")), ("files", ("А.png", b"2", "image/png"))]
    assert client.post("/batches", headers=as_user(), files=twice).status_code == 400


def test_reference_punctuation_after_a_space_belongs_to_the_word() -> None:
    """«соєвий ;» у Word — пробіл набору еталона: знак іде до слова, інакше кожне таке місце — розбіжність «Знак»."""
    from label_audit.reference_loader import _tokens_from_chars

    text = "лецитин соєвий ; стабілізатор ( вода , цукор ) « Вишня » 75 %"
    tokens = _tokens_from_chars([(ch, False) for ch in text], 0)
    assert [t.text for t in tokens] == [
        "лецитин",
        "соєвий;",
        "стабілізатор",
        "(вода,",
        "цукор)",
        "«Вишня»",
        "75",
    ]
    assert [t.index for t in tokens] == list(range(7))
    assert [t.loose for t in tokens] == ["", ";", "", "(,", ")", "«»", ""]


def test_spaced_punctuation_of_the_reference_is_not_a_printing_error() -> None:
    """Макет набрано так само, як еталон («соєвий ;»): окремий знак розпізнавання не бачить — це не розбіжність."""
    from label_audit.comparator import _only_loose_marks
    from label_audit.models import RefToken

    spaced = RefToken("соєвий;", "соєвий", False, 0, 0, loose=";")
    assert _only_loose_marks([spaced], "соєвий")
    assert not _only_loose_marks([spaced], "соєвий,")
    assert not _only_loose_marks([RefToken("соєвий;", "соєвий", False, 0, 0)], "соєвий")


def test_ocr_number_confusions_are_not_critical() -> None:
    """«3,9 g» прочитане як «369», «34 g» — як «349»: перевірте очима, а не «виправте число»."""
    from label_audit.comparator import _ocr_number_confusion, _soften_ocr_number_confusions
    from label_audit.models import Issue

    assert _ocr_number_confusion("3,9", "369") and _ocr_number_confusion("34", "349")
    assert not _ocr_number_confusion("6,5", "6,8") and not _ocr_number_confusion("34", "35")
    real = Issue(kind="number", severity="critical", expected="6,5", actual="6,8", message="")
    read = Issue(kind="number", severity="critical", expected="3,9", actual="369", message="")
    _soften_ocr_number_confusions([real, read])
    assert real.severity == "critical" and (read.kind, read.severity) == ("review", "warning")
