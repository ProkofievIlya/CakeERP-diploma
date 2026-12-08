"""Еталон із CakeERP: текст етикетки рецептури (етап 4) замість окремого файлу Word.

Django будує текст етикетки сам (склад за спаданням маси, алергени ВЕЛИКИМИ, поживна цінність, маса,
зберігання) — GET /api/recipes/<id>/label/. Тут цей текст стає HTML-еталоном: алергени ВЕЛИКИМИ
ще й жирні, бо на друкованій етикетці алерген виділяють саме жирним шрифтом.
"""

from __future__ import annotations

import contextlib
import html
import re
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException, status

from .config import get_settings
from .i18n import tr

_WORD = re.compile(r"(\s+)")
_UNSAFE = re.compile(r'[<>:"/\\|?*]+')


def _is_allergen_word(word: str) -> bool:
    """Слово ВЕЛИКИМИ (щонайменше дві літери) — у тексті етикетки CakeERP так позначено алерген."""
    letters = [c for c in word if c.isalpha()]
    return len(letters) >= 2 and all(c.isupper() for c in letters)


def label_html(label: dict[str, Any]) -> str:
    """HTML-еталон: кожен рядок тексту етикетки — абзац, алергени жирним."""
    paragraphs = []
    for line_no, line in enumerate(str(label.get("text") or "").splitlines()):
        parts = []
        for piece in _WORD.split(line):
            escaped = html.escape(piece)
            # перший рядок — назва виробу: її великі літери не алергени
            parts.append(f"<b>{escaped}</b>" if line_no and _is_allergen_word(piece) else escaped)
        paragraphs.append(f"<p>{''.join(parts)}</p>")
    return "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body>" + "\n".join(paragraphs) + "</body></html>"


def fetch_label(recipe_id: int, token: str) -> dict[str, Any]:
    """Дані етикетки рецептури з API CakeERP від імені користувача (його права діють і тут)."""
    settings = get_settings()
    url = f"{settings.django_api.rstrip('/')}/recipes/{recipe_id}/label/"
    try:
        response = httpx.get(url, headers=settings.django_headers(token), timeout=30)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail=tr("API CakeERP недоступне, спробуйте пізніше.")
        ) from exc
    if response.status_code == 404:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=tr("Рецептуру не знайдено."))
    if response.status_code != 200:
        detail = tr("Етикетку рецептури не вдалося отримати з CakeERP.")
        with contextlib.suppress(ValueError):
            detail = str(response.json().get("detail") or detail)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=detail)
    data: dict[str, Any] = response.json()
    if not str(data.get("text") or "").strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=tr("У рецептури немає тексту етикетки."))
    return data


def reference_file_name(label: dict[str, Any]) -> str:
    """Назва файлу еталона = назва виробу: вона ж стає назвою в протоколі."""
    name = _UNSAFE.sub(" ", str(label.get("name") or "етикетка")).strip(" .")[:80] or "етикетка"
    return f"{name}.html"


def write_reference(label: dict[str, Any], folder: Path) -> Path:
    """Пише HTML-еталон у папку задачі й повертає шлях."""
    path = folder / reference_file_name(label)
    path.write_text(label_html(label), encoding="utf-8")
    return path
