"""Великі макети: текстовий шар PDF із браузера, кольорове тло, етикетки латиницею."""

from __future__ import annotations

import io
import json
from typing import Any

import numpy as np
import pytest
from conftest import LABEL_LINES, label_png, needs_ocr, reference_docx
from fastapi.testclient import TestClient
from PIL import Image

from label_audit.flatten import flatten_background
from label_audit.languages import pick_languages
from label_audit.models import Paragraph, ReferenceDoc, RefToken
from labels_service import checks


def _reference(text: str) -> ReferenceDoc:
    tokens = [RefToken(word, word.lower(), False, 0, i) for i, word in enumerate(text.split())]
    return ReferenceDoc(path="x.docx", kind="docx", paragraphs=[Paragraph(0, tokens)], has_bold=False)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Zutaten: Wasser, WEIZENMEHL, Margarine, Zucker, Speisesalz, gesättigte Fettsäuren, Eiweiß", "deu+eng"),
        ("Składniki: mąka pszenna, cukier, masło, jaja, sól, śmietana, żelatyna", "pol+eng"),
        ("Ingredients: wheat flour, sugar, butter, eggs, salt, cream, natural flavouring", "eng"),
        ("Склад: борошно пшеничне, цукор, масло вершкове, яйця курячі, сіль", "ukr+eng"),
    ],
)
def test_reading_languages_follow_the_reference_script(text: str, expected: str) -> None:
    assert pick_languages(_reference(text)) == expected


def test_flattening_turns_coloured_background_white_and_keeps_letters_black() -> None:
    png = label_png(LABEL_LINES, background="#1f9aa5", ink="#202530")
    image = np.array(Image.open(io.BytesIO(png)).convert("RGB"))[:, :, ::-1].copy()
    flat = flatten_background(image)
    gray = flat[:, :, 0]
    assert set(np.unique(gray)) <= {0, 255}
    assert 0.01 < float((gray == 0).mean()) < 0.25  # літери, а не суцільна заливка


def _layer(words: list[tuple[str, int, int, int, int]]) -> bytes:
    return json.dumps(
        {
            "version": 1,
            "source": "макет.pdf",
            "words": [
                {"text": t, "x": x, "y": y, "w": w, "h": h, "bold": t.isupper(), "page": 0, "line": i // 4}
                for i, (t, x, y, w, h) in enumerate(words)
            ],
        }
    ).encode()


def test_text_layer_json_is_validated(tmp_path: Any) -> None:
    good = tmp_path / "a.json"
    good.write_bytes(_layer([("Склад:", 10, 10, 80, 20), ("!!!", 0, 0, 5, 5), ("цукор", 100, 10, 60, 20)]))
    words = checks.read_text_layer(good)
    assert [w.text for w in words] == ["Склад:", "цукор"]  # «!!!» — не слово, як і в pdfium
    assert words[0].conf == 99.0 and words[0].line_id == "pdf0-l0"
    for bad in (b"not json", b'{"version": 2, "words": []}', b'{"version": 1, "words": [{"text": "x"}]}'):
        path = tmp_path / "b.json"
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            checks.read_text_layer(path)


def test_broken_text_layer_is_rejected_before_queueing(client: TestClient, as_user: Any) -> None:
    files = {
        "layout": ("торт.jpg", label_png(LABEL_LINES), "image/jpeg"),
        "reference": ("торт.docx", reference_docx(LABEL_LINES), "application/octet-stream"),
        "text_layer": ("торт.jpg.layer.json", b"{", "application/json"),
    }
    response = client.post("/audits", headers=as_user(), files=files)
    assert response.status_code == 400 and "Текстовий шар PDF" in response.json()["detail"]


@needs_ocr
def test_text_layer_from_the_browser_gives_exact_words(client: TestClient, as_user: Any) -> None:
    # картинка без тексту (як фото макета), а слова — з текстового шару, який прочитав браузер
    blank = io.BytesIO()
    Image.new("RGB", (1100, 900), "white").save(blank, format="PNG")
    words = [word for line in LABEL_LINES for word, _bold in line]
    boxes = [(word, 60 + (i % 6) * 170, 60 + (i // 6) * 64, 150, 40) for i, word in enumerate(words)]
    files = {
        "layout": ("торт.png", blank.getvalue(), "image/png"),
        "reference": ("торт.docx", reference_docx(LABEL_LINES), "application/octet-stream"),
        "text_layer": ("торт.png.layer.json", _layer(boxes), "application/json"),
    }
    job = client.post("/audits", headers=as_user(), files=files).json()
    assert job["status"] == "done", job["error"]
    stats = job["result"]["stats"]
    assert stats["matched_tokens"] == stats["ref_tokens"]
    assert any("текстового шару PDF" in note for note in job["result"]["notes"])
    assert "text_layer" in {f["role"] for f in job["files"]}


@needs_ocr
def test_text_on_coloured_background_is_read(client: TestClient, as_user: Any) -> None:
    layout = label_png(LABEL_LINES, background="#1f9aa5", ink="#202530")
    files = {
        "layout": ("торт.png", layout, "image/png"),
        "reference": ("торт.docx", reference_docx(LABEL_LINES), "application/octet-stream"),
    }
    job = client.post("/audits", headers=as_user(), files=files).json()
    assert job["status"] == "done", job["error"]
    assert job["result"]["stats"]["match_ratio"] >= 0.9
