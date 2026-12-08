"""Мова відповідей API: українська за замовчуванням, англійська за заголовком Accept-Language.

Ключ перекладу — сам український текст (як t() у фронтенді й gettext у Django), переклади — locale/en.json.
Тексти, які створює рушій перевірки (повідомлення про розбіжності, протоколи), — дані й лишаються українською.
"""

from __future__ import annotations

import json
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

_LANGUAGE: ContextVar[str] = ContextVar("labels_language", default="uk")
LOCALE_DIR = Path(__file__).with_name("locale")


@lru_cache
def catalog(language: str) -> dict[str, str]:
    """Переклади для мови; для української — порожньо (ключ і є текстом)."""
    path = LOCALE_DIR / f"{language}.json"
    if language == "uk" or not path.is_file():
        return {}
    data: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
    return data


def pick_language(header: str | None) -> str:
    """uk або en з Accept-Language («en-US,en;q=0.9» → en)."""
    for part in (header or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in ("uk", "en"):
            return code
    return "uk"


def set_language(language: str) -> None:
    _LANGUAGE.set(language)


def tr(text: str, **params: object) -> str:
    """Переклад рядка поточною мовою запиту; {name} підставляються після перекладу."""
    translated = catalog(_LANGUAGE.get()).get(text, text)
    return translated.format(**params) if params else translated
