"""Вибір мов розпізнавання за текстом еталона.

Російська модель поруч з українською підставляє «и» замість «і», «е» замість «є»
і зайві «э». На українській етикетці це дає хибні помилки, тому російська
модель підключається лише тоді, коли такий текст є в самому еталоні.
"""

from __future__ import annotations

from label_audit.models import ReferenceDoc

_UKRAINIAN_ONLY = set("іїєґІЇЄҐ")
_RUSSIAN_ONLY = set("ыэъёЫЭЪЁ")
_GERMAN_ONLY = set("äöüßÄÖÜẞ")
_POLISH_ONLY = set("ąćęłńśźżĄĆĘŁŃŚŹŻ")


def _latin_languages(reference: ReferenceDoc) -> str | None:
    """Еталон латиницею (етикетка для Німеччини чи Польщі): кирилична модель тут лише шкодить
    (MIT → «міт»), тож читаємо мовою еталона + англійською. None — еталон кириличний."""
    latin = cyrillic = german = polish = 0
    for token in reference.tokens:
        for char in token.text:
            if not char.isalpha():
                continue
            if "\u0400" <= char <= "\u04ff":
                cyrillic += 1
            else:
                latin += 1
                german += char in _GERMAN_ONLY
                polish += char in _POLISH_ONLY
    if latin < 20 or latin < cyrillic * 3:
        return None
    languages = [code for code, count in (("deu", german), ("pol", polish)) if count >= 2]
    return "+".join([*languages, "eng"])


def pick_languages(reference: ReferenceDoc, requested: str = "auto") -> str:
    """auto → українська + англійська; російська модель додається, якщо такий текст є в еталоні;
    еталон латиницею — німецька чи польська + англійська."""
    if requested and requested != "auto":
        return requested
    latin = _latin_languages(reference)
    if latin:
        return latin
    ukrainian = russian = 0
    for token in reference.tokens:
        for char in token.text:
            if char in _UKRAINIAN_ONLY:
                ukrainian += 1
            elif char in _RUSSIAN_ONLY:
                russian += 1
    if russian >= 2 and ukrainian == 0:
        return "rus+eng"
    if russian >= 2:
        return "ukr+rus+eng"
    return "ukr+eng"
