"""Векторні макети дизайнерів: AI (PDF-сумісний), EPS і SVG → PDF перед перевіркою."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest
from conftest import LABEL_LINES, needs_ocr, reference_docx
from fastapi.testclient import TestClient

from label_audit.vector_formats import VectorFormatError, convert, is_vector

needs_gs = pytest.mark.skipif(shutil.which("gs") is None, reason="немає Ghostscript")
needs_rsvg = pytest.mark.skipif(shutil.which("rsvg-convert") is None, reason="немає rsvg-convert")


def label_svg(lines: list[list[tuple[str, bool]]]) -> bytes:
    """Макет у SVG із живим текстом (як експорт з Illustrator чи Figma)."""
    rows = []
    for index, line in enumerate(lines):
        spans = "".join(
            f'<tspan font-weight="{"bold" if bold else "normal"}">{escape(word)} </tspan>' for word, bold in line
        )
        rows.append(
            f'<text xml:space="preserve" x="40" y="{70 + index * 60}" font-family="DejaVu Sans" font-size="30">{spans}</text>'
        )
    body = "".join(rows)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="{120 + len(lines) * 60}">'
        f'<rect width="100%" height="100%" fill="white"/>{body}</svg>'
    ).encode()


EPS = b"""%!PS-Adobe-3.0 EPSF-3.0
%%BoundingBox: 0 0 300 100
/DejaVuSans findfont 20 scalefont setfont
20 50 moveto (Zutaten: Zucker) show
showpage
"""


def test_only_designer_formats_are_converted() -> None:
    assert is_vector("макет.AI") and is_vector("a.eps") and is_vector("a.svg")
    assert not is_vector("a.pdf") and not is_vector("a.jpg")


def test_pdf_compatible_ai_is_used_as_pdf(tmp_path: Path) -> None:
    source = tmp_path / "торт.ai"
    source.write_bytes(b"%PDF-1.6\n%illustrator\n")
    out = tmp_path / "out"
    out.mkdir()
    target = convert(source, out)
    assert target.name == "торт.pdf" and target.read_bytes().startswith(b"%PDF")


def test_ai_without_pdf_content_gets_a_clear_message(tmp_path: Path) -> None:
    source = tmp_path / "торт.ai"
    source.write_bytes(b"\x00\x01binary")
    with pytest.raises(VectorFormatError, match="PDF-сумісний"):
        convert(source, tmp_path)


@needs_gs
def test_eps_becomes_pdf(tmp_path: Path) -> None:
    source = tmp_path / "торт.eps"
    source.write_bytes(EPS)
    target = convert(source, tmp_path)
    assert target.read_bytes().startswith(b"%PDF")


@needs_gs
def test_broken_eps_is_reported(tmp_path: Path) -> None:
    source = tmp_path / "торт.eps"
    source.write_bytes(b"%!PS-Adobe-3.0\n this is not postscript {{{ \n")
    with pytest.raises(VectorFormatError, match="не вдалося"):
        convert(source, tmp_path)


@needs_ocr
@needs_rsvg
def test_svg_layout_is_checked_by_its_live_text(client: TestClient, as_user: Any) -> None:
    files = {
        "layout": ("торт.svg", label_svg(LABEL_LINES), "image/svg+xml"),
        "reference": ("торт.docx", reference_docx(LABEL_LINES), "application/octet-stream"),
    }
    job = client.post("/audits", headers=as_user(), files=files).json()
    assert job["status"] == "done", job["error"]
    stats = job["result"]["stats"]
    assert stats["matched_tokens"] == stats["ref_tokens"]
    assert any("текстового шару PDF" in note for note in job["result"]["notes"])


def test_unsupported_ai_fails_the_job_with_a_message(client: TestClient, as_user: Any) -> None:
    files = {
        "layout": ("торт.ai", b"\x00\x01binary", "application/octet-stream"),
        "reference": ("торт.docx", reference_docx(LABEL_LINES), "application/octet-stream"),
    }
    job = client.post("/audits", headers=as_user(), files=files).json()
    assert job["status"] == "failed"
    assert "PDF-сумісний" in job["error"]


def test_svg_and_mislabelled_files_never_open_as_a_page(client: TestClient, as_user: Any) -> None:
    """SVG може містити скрипт: у браузері він лише завантажується; тип файлу — за розширенням, не за браузером."""
    files = {
        "layout": ("торт.svg", label_svg(LABEL_LINES), "image/svg+xml"),
        "reference": ("торт.html", b"<script>alert(1)</script>", "image/png"),
    }
    job = client.post("/audits", headers=as_user(), files=files).json()
    for role in ("layout", "reference"):
        item = next(f for f in job["files"] if f["role"] == role)
        response = client.get(f"/jobs/{job['id']}/files/{item['id']}?inline=true", headers=as_user())
        assert response.headers["content-type"] == "application/octet-stream"
        assert "sandbox" in response.headers["content-security-policy"]
    assert next(f for f in job["files"] if f["role"] == "reference")["content_type"] == "text/html"
