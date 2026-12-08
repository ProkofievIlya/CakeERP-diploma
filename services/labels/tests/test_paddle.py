"""PP-OCRv6 (RapidOCR) для етикеток латиницею; кирилицю й далі читає Tesseract."""

from __future__ import annotations

import itertools
from typing import Any

import pytest
from conftest import label_png, needs_ocr, reference_docx
from fastapi.testclient import TestClient

from label_audit import paddle_ocr

needs_paddle = pytest.mark.skipif(not paddle_ocr.available(), reason="немає rapidocr/onnxruntime")

GERMAN: list[list[tuple[str, bool]]] = [
    [("Napoleon", False), ("Blätterteig-Schichttorte", False)],
    [
        ("Zutaten:", False),
        ("WEIZENMEHL,", True),
        ("Zucker,", False),
        ("Butter", False),
        ("(MILCH),", True),
        ("Margarine,", False),
        ("Speisesalz.", False),
    ],
    [("Nährwerte", False), ("je", False), ("100", False), ("g:", False), ("Energie", False), ("1650", False)],
    [("Mindestens", False), ("haltbar", False), ("bis:", False), ("siehe", False), ("Verpackung.", False)],
]


@pytest.mark.parametrize(
    ("languages", "expected"),
    [("deu+eng", True), ("pol+eng", True), ("eng", True), ("ukr+eng", False), ("rus", False), ("", False)],
)
def test_paddle_is_used_only_for_latin_labels(languages: str, expected: bool, monkeypatch: Any) -> None:
    monkeypatch.setattr(paddle_ocr, "available", lambda: True)
    assert paddle_ocr.use_for(languages) is expected


def test_paddle_can_be_switched_off(monkeypatch: Any) -> None:
    monkeypatch.setenv("LABEL_AUDIT_PADDLE", "0")
    assert not paddle_ocr.available()
    monkeypatch.setenv("LABEL_AUDIT_PADDLE_SIDE", "abc")
    assert paddle_ocr.side() == paddle_ocr.DEFAULT_SIDE


@needs_ocr
@needs_paddle
def test_german_label_is_read_by_pp_ocr(client: TestClient, as_user: Any) -> None:
    files = {
        "layout": ("torte.png", label_png(GERMAN, background="#c8102e", ink="white"), "image/png"),
        "reference": ("torte.docx", reference_docx(GERMAN), "application/octet-stream"),
    }
    job = client.post("/audits", headers=as_user(), files=files).json()
    assert job["status"] == "done", job["error"]
    result = job["result"]
    assert result["stats"]["match_ratio"] >= 0.9
    assert any("PP-OCRv6" in note for note in result["notes"])


def test_threads_follow_omp_num_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMP_NUM_THREADS", "1")
    assert paddle_ocr._threads() == 1
    monkeypatch.delenv("OMP_NUM_THREADS")
    assert 1 <= paddle_ocr._threads() <= 4


def test_strips_cover_sheet_once_with_overlap() -> None:
    strips = paddle_ocr._strips(1000, 400, 160)
    assert strips[0][0] == 0 and strips[-1][1] == 1000
    assert all(end - start == 400 for start, end, _, _ in strips)
    # «свої» ділянки смуг ідуть впритул: кожне слово береться рівно з однієї смуги
    owned = [(own_from, own_to) for _, _, own_from, own_to in strips]
    assert owned[0][0] == 0 and owned[-1][1] == 1000
    assert all(left[1] == right[0] for left, right in itertools.pairwise(owned))
    assert paddle_ocr._strips(300, 400, 160) == [(0, 300, 0, 300)]


def test_rec_batch_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LABEL_AUDIT_PADDLE_REC_BATCH", "1")
    assert paddle_ocr.rec_batch() == 1
    monkeypatch.setenv("LABEL_AUDIT_PADDLE_REC_BATCH", "x")
    assert paddle_ocr.rec_batch() == 6


def test_empty_result_line_is_skipped() -> None:
    assert paddle_ocr._items(("", 1.0, None)) == []
    word = ("Hallo", 0.9, [[0, 0], [5, 0], [5, 5], [0, 5]])
    assert paddle_ocr._items((word,)) == [word]
