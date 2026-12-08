"""«Макет у макет», перевірка еталона й переклад через API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from conftest import LABEL_LINES, layout_pdf, reference_docx
from fastapi.testclient import TestClient

TEXT = ["Торт «Тестовий»", "Склад: борошно, цукор, молоко.", "Маса нетто: 500 г.", "Зберігати при +2…+6 °C."]


def _layout(client: TestClient, headers: dict[str, str], before: bytes, after: bytes) -> dict[str, Any]:
    response = client.post(
        "/layouts",
        headers=headers,
        files={"before": ("макет.pdf", before, "application/pdf"), "after": ("макет.pdf", after, "application/pdf")},
    )
    assert response.status_code == 202, response.text
    job: dict[str, Any] = response.json()
    assert job["status"] == "done", job["error"]
    return job


def test_identical_layouts_match_fully(client: TestClient, as_user: Any) -> None:
    pdf = layout_pdf(TEXT)
    job = _layout(client, as_user(), pdf, pdf)
    pair = job["result"]["pairs"][0]
    assert job["verdict"] == "ok" and pair["text_ok"] and pair["verdict"] == "ЗБІГАЄТЬСЯ ПОВНІСТЮ"
    assert pair["layers_separated"] and pair["size_match"]
    assert "Файли однакові байт у байт." in pair["notes"]
    assert pair["similarity"] == {"text": 100.0, "images": 100.0}
    assert pair["headline"] == {"main": [], "minor": []}
    assert pair["level"] == "ok" and pair["level_title"] == "Збігається"
    # однакові назви файлів не плутаються: новий отримує позначку
    assert {f["name"] for f in job["files"] if f["role"] in ("before", "after")} == {"макет.pdf", "новий_макет.pdf"}


def test_changed_digit_is_found_with_a_box(client: TestClient, as_user: Any) -> None:
    job = _layout(client, as_user(), layout_pdf(TEXT), layout_pdf(TEXT, shift_word=("500", "560")))
    pair = job["result"]["pairs"][0]
    # змінене число — не «брак», а «є зміни — перевірте»: людина дивиться рамку
    assert job["verdict"] == "review" and not pair["text_ok"]
    assert pair["level"] == "review" and pair["level_title"] == "Є зміни — перевірте"
    assert "Це не брак" in pair["level_reason"]
    text = [r for r in pair["regions"] if r["kind"] == "text"]
    assert text and all(len(r["box"]) == 4 for r in text)
    assert pair["summary"][0]["state"] == "bad"
    # людською мовою: скільки місць і що головне; схожість — частка незміненої сторінки
    assert pair["summary"][0]["title"].startswith("Текст: змінено ")
    assert pair["headline"]["main"][0].startswith("текст (")
    assert 90 < pair["similarity"]["text"] < 100
    roles = {f["role"] for f in job["files"]}
    assert {"report", "map", "diff", "after_0", "before_0"} <= roles


def test_layout_decisions_change_verdict_and_go_to_the_report(client: TestClient, as_user: Any) -> None:
    headers = as_user()
    job = _layout(client, headers, layout_pdf(TEXT), layout_pdf(TEXT, shift_word=("500", "560")))
    pair = job["result"]["pairs"][0]
    texts = [i for i, r in enumerate(pair["regions"]) if r["kind"] == "text"]
    assert texts and pair["page_px"] and pair["decisions"] == {}
    url = f"/jobs/{job['id']}/layout/0/regions"
    # «не помилка» для всіх місць тексту: текст 100 %, пара перевірена
    for index in texts:
        response = client.put(f"{url}/{index}", headers=headers, json={"decision": "ok", "reason": "нова ціна"})
        assert response.status_code == 200, response.text
    done = response.json()
    checked = done["result"]["pairs"][0]
    assert checked["similarity"]["text"] == 100.0 and checked["decisions"][str(texts[0])]["reason"] == "нова ціна"
    if all(r["kind"] not in ("image", "other") for r in checked["regions"]):
        assert checked["level"] == "ok" and done["verdict"] == "ok"
    # «помилка» — вердикт «Є помилки»
    marked = client.put(f"{url}/{texts[0]}", headers=headers, json={"decision": "error"}).json()
    assert marked["verdict"] == "fail" and marked["result"]["pairs"][0]["level_title"] == "Є помилки"
    # скасувати рішення
    cleared = client.put(f"{url}/{texts[0]}", headers=headers, json={"decision": "clear"}).json()
    assert str(texts[0]) not in cleared["result"]["pairs"][0]["decisions"]
    assert client.put(f"{url}/999", headers=headers, json={"decision": "ok"}).status_code == 404
    sheet = client.get(f"/jobs/{job['id']}/layout-sheet", headers=headers)
    assert sheet.status_code == 200 and sheet.content[:2] == b"PK"


def test_layout_batch_pairs_by_article(client: TestClient, as_user: Any) -> None:
    files = [
        ("files", ("104912_оригінал.pdf", layout_pdf(TEXT), "application/pdf")),
        # інші байти (порожній рядок), той самий друк
        ("files", ("104912_новий.pdf", layout_pdf([*TEXT, " "]), "application/pdf")),
        ("files", ("205078_оригінал.pdf", layout_pdf(TEXT[:3]), "application/pdf")),
        ("files", ("205078_новий.pdf", layout_pdf(TEXT[:3], shift_word=("цукор", "сіль")), "application/pdf")),
    ]
    job = client.post("/layouts/batch", headers=as_user(), files=files).json()
    assert job["status"] == "done", job["error"]
    pairs = job["result"]["pairs"]
    assert len(pairs) == 2
    assert {p["text_ok"] for p in pairs} == {True, False}


def test_layout_rejects_unknown_format(client: TestClient, as_user: Any) -> None:
    response = client.post(
        "/layouts",
        headers=as_user(),
        files={"before": ("a.exe", b"MZ", "application/octet-stream"), "after": ("b.pdf", b"%PDF", "application/pdf")},
    )
    assert response.status_code == 400
    assert "формат" in response.json()["detail"]


def test_reference_check_finds_unhighlighted_allergen_and_typo(client: TestClient, as_user: Any) -> None:
    lines = [
        [("Склад:", False), ("борошно", False), ("пшеничне,", True), ("цукор,", False), ("молоко", False)],
        [("сухе,", False), ("емульгатор", False), ("лецетин", False), ("соєвий.", True)],
    ]
    files = {"reference": ("Торт.docx", reference_docx(lines), "application/octet-stream")}
    job = client.post("/references", headers=as_user(), files=files).json()
    assert job["status"] == "done", job["error"]
    kinds = {f["kind"] for f in job["result"]["findings"]}
    assert "allergen" in kinds
    assert job["verdict"] == "review"
    assert job["result"]["summary"].startswith("Підказки")


def test_two_references_show_what_changed(client: TestClient, as_user: Any) -> None:
    old = reference_docx(LABEL_LINES)
    new_lines = [[(("700" if w == "500" else w), b) for w, b in line] for line in LABEL_LINES]
    files = {
        "reference": ("Торт.docx", old, "application/octet-stream"),
        "new_reference": ("Торт_новий.docx", reference_docx(new_lines), "application/octet-stream"),
    }
    job = client.post("/references", headers=as_user(), files=files).json()
    assert job["status"] == "done", job["error"]
    changes = job["result"]["changes"]
    assert any(c["before"] == "500" and c["after"] == "700" and "число" in c["flags"] for c in changes)
    assert any(f["role"] == "changes" for f in job["files"])


def test_reference_from_recipe_flags_an_allergen_cakeerp_did_not_mark(
    client: TestClient, as_user: Any, django: Any
) -> None:
    # у сировини «вершки» в CakeERP не вказано алерген — перевірка еталона це помічає
    django.labels[3] = {
        "recipe": 3,
        "name": "Еклер",
        "text": "Еклер\nСклад: борошно ПШЕНИЧНЕ, вершки, ЯЙЦЯ.\nМаса нетто: 70 г.",
    }
    job = client.post("/references", headers=as_user(), data={"recipe_id": "3"}).json()
    assert job["status"] == "done", job["error"]
    assert job["title"] == "Еклер" and job["result"]["kind"] == "html"
    allergens = [f["text"] for f in job["result"]["findings"] if f["kind"] == "allergen"]
    assert allergens == ["вершки"]


def test_translation_without_models_explains_why(client: TestClient, as_user: Any) -> None:
    response = client.post(
        "/translations", headers=as_user(), files={"layout": ("de.pdf", layout_pdf(TEXT), "application/pdf")}
    )
    assert response.status_code == 409
    assert "DEEPL_API_KEY" in response.json()["detail"]


def test_translation_with_models(client: TestClient, as_user: Any, monkeypatch: Any) -> None:
    """Моделей у CI немає: рушій перекладу підмінено, перевіряється шлях API → задача → Word."""
    from label_audit.translation_docx import TranslationOutput
    from label_audit.translator import Segment, TranslatedBlock
    from labels_service import checks

    monkeypatch.setattr(checks, "translation_languages", lambda: [{"code": "de", "name": "Німецька"}])

    def fake_translate(
        layout: str, language: str, checked_by: str, out_path: str, progress: Any = None, translator_factory: Any = None
    ) -> Any:
        Path(out_path).write_bytes(reference_docx([[("Склад:", False), ("ПШЕНИЦЯ", True)]]))
        block = TranslatedBlock(
            "ingredients", "Zutaten: WEIZEN", [Segment("Склад: "), Segment("ПШЕНИЦЯ", True)], quality=0.92
        )
        return TranslationOutput(layout, out_path, "de", "Німецька", "pdf-text", [block], ["тест"])

    monkeypatch.setattr("label_audit.translation_docx.translate_layout", fake_translate)
    assert client.get("/meta", headers=as_user()).json()["translation"] is True
    bad = client.post(
        "/translations",
        headers=as_user(),
        files={"layout": ("de.pdf", b"%PDF", "application/pdf")},
        data={"language": "xx"},
    )
    assert bad.status_code == 400
    job = client.post(
        "/translations",
        headers=as_user(),
        files={"layout": ("de.pdf", b"%PDF", "application/pdf")},
        data={"language": "de"},
    ).json()
    assert job["status"] == "done", job["error"]
    block = job["result"]["blocks"][0]
    assert block["translated"] == "Склад: ПШЕНИЦЯ" and block["segments"][1] == ["ПШЕНИЦЯ", True]
    assert block["section_title"] == "Склад" and job["result"]["quality_title"] == "добра"
    assert any(f["role"] == "translation" for f in job["files"])


def test_layout_batch_takes_the_pairs_seen_on_the_screen(client: TestClient, as_user: Any) -> None:
    # без артикулів у назві сервер пар не склав би, а людина бачила їх на екрані й вирішила сама
    files = [
        ("files", ("перший.pdf", layout_pdf(TEXT[:3]), "application/pdf")),
        ("files", ("другий.pdf", layout_pdf(TEXT[:3], shift_word=("цукор", "сіль")), "application/pdf")),
        ("files", ("третій.pdf", layout_pdf(TEXT[:3]), "application/pdf")),
    ]
    job = client.post("/layouts/batch", headers=as_user(), files=files, data={"pairs": "[[0, 1], [0, 2]]"}).json()
    assert job["status"] == "done", job["error"]
    assert job["title"] == "Макет у макет: 2 пар"
    pairs = job["result"]["pairs"]
    assert [p["text_ok"] for p in pairs] == [False, True]
    for bad in ("[[0, 0]]", "[[0, 5]]", "[[0]]", "{}", "так", "[[true, 1]]"):
        response = client.post("/layouts/batch", headers=as_user(), files=files, data={"pairs": bad})
        assert response.status_code == 400, bad


def test_places_are_counted_in_ukrainian() -> None:
    from labels_service.checks import _places

    assert [_places(n) for n in (1, 2, 5, 11, 21, 844)] == [
        "1 місце",
        "2 місця",
        "5 місць",
        "11 місць",
        "21 місце",
        "844 місця",
    ]


def test_only_another_barcode_is_a_real_discrepancy() -> None:
    from types import SimpleNamespace

    from labels_service.checks import layout_level

    code = SimpleNamespace(code="4032549053083")
    other = SimpleNamespace(code="4032549053090")
    same = SimpleNamespace(barcodes_ok=True, text_ok=False, barcodes_before=[code], barcodes_after=[code])
    level, reason = layout_level(
        same, {"text": 96.0, "images": 100.0}, {"main": ["текст (2 місця)"], "minor": ["колір фону"]}
    )
    assert level == "review" and reason.startswith("Штрихкод той самий. Змінилося: текст (2 місця), колір фону.")
    wrong = SimpleNamespace(barcodes_ok=False, text_ok=True, barcodes_before=[code], barcodes_after=[other])
    assert layout_level(wrong, {"text": 99.9, "images": 100.0}, {"main": [], "minor": []}) == (
        "fail",
        "Штрихкод на новому макеті інший: 4032549053083 → 4032549053090.",
    )
