"""Перевірка, що рушій можна запустити: Tesseract і мовні дані на місці."""

from __future__ import annotations

from label_audit.ocr_engine import OcrError, find_tesseract, tessdata_dir


def readiness() -> list[str]:
    """Порожній список — Tesseract і мовні дані на місці. Інакше — текст помилки."""
    try:
        find_tesseract()
        tessdata_dir()
    except OcrError as exc:
        return [str(exc)]
    return []
