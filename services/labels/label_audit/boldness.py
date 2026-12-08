"""Жирне накреслення за товщиною штриха.

OCR не каже, жирна літера чи ні. Товщина штриха порівнюється
з висотою літери, щоб великий звичайний заголовок не здавався жирним.
Якщо в еталоні слово жирне, а на макеті штрих як у звичайного тексту
цієї етикетки — це помилка.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

import cv2
import numpy as np

from label_audit.models import Issue, OcrWord


@dataclass
class BoldModel:
    reliable: bool
    checked: int
    ok: int
    findings: list[tuple[OcrWord, str]]


def measure_stroke(gray: np.ndarray, box: tuple[int, int, int, int]) -> float | None:
    """Товщина штриха в пікселях цього зображення. None — нема чого міряти."""
    x, y, w, h = box
    if w < 3 or h < 8:
        return None
    height, width = gray.shape[:2]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(width, x + w), min(height, y + h)
    roi = gray[y1:y2, x1:x2]
    if roi.size < 40:
        return None
    _, ink = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    fill = float(ink.mean())
    if fill < 4 or fill > 190:
        return None
    dist = cv2.distanceTransform(ink, cv2.DIST_L2, 3)
    values = dist[ink > 0]
    if values.size < 20:
        return None
    return float(np.percentile(values, 80)) * 2.0


def measure_weight(gray: np.ndarray, box: tuple[int, int, int, int]) -> float | None:
    """Товщина вертикального штриха щодо висоти самої літери.

    Лінійка таблиці й сусідній рядок у рамці не беруть участі: береться
    смуга фарби біля центру слова. Великий кегль сам по собі жирним не вважається.
    """
    x, y, w, h = box
    height, width = gray.shape[:2]
    x1, y1 = max(0, int(x)), max(0, int(y))
    x2, y2 = min(width, int(x + w)), min(height, int(y + h))
    if x2 - x1 < 4 or y2 - y1 < 6:
        return None
    roi = gray[y1:y2, x1:x2]
    _, ink = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    rows = ink.mean(axis=1).astype(float)
    rows[rows > 180] = 0
    peak = float(rows.max()) if rows.size else 0.0
    if peak < 20:
        return None
    active = rows >= peak * 0.4
    bands: list[tuple[int, int]] = []
    start = None
    flags = list(active) + [False]
    for index, bit in enumerate(flags):
        if bit and start is None:
            start = index
        elif not bit and start is not None:
            if index - start >= 6:
                bands.append((start, index))
            start = None
    if not bands:
        return None
    center = roi.shape[0] / 2.0
    top, bottom = min(bands, key=lambda band: abs((band[0] + band[1]) / 2.0 - center))
    band = ink[top:bottom]
    ink_h = band.shape[0]
    dist = cv2.distanceTransform(band, cv2.DIST_L2, 3)
    widths: list[float] = []
    for column in range(dist.shape[1]):
        peak_col = float(dist[:, column].max())
        if peak_col >= 0.6:
            widths.append(peak_col * 2.0)
    if len(widths) < 4:
        return None
    widths.sort()
    cut = max(1, len(widths) // 5)
    core = widths[cut:-cut] or widths
    return float(np.median(core)) / float(ink_h)


_CAPS_FACTOR = 1.5


def _is_caps(text: str) -> bool:
    letters = [char for char in text if char.isalpha()]
    return len(letters) >= 3 and all(char.isupper() for char in letters)


def _stroke_weight(word: OcrWord) -> float | None:
    """Товщина штриха щодо висоти літери. Від кеглю не залежить.

    У слів лише з великих літер висота «смуги фарби» — уся висота літери, а не
    висота малої. За тієї самої жирності відношення в них нижче приблизно в півтора раза.
    """
    value: float | None
    if word.weight is not None and word.weight > 0:
        value = word.weight
    else:
        height = word.bbox[3]
        if word.stroke is None or height < 8:
            return None
        value = word.stroke / float(height)
    if _is_caps(word.text):
        value *= _CAPS_FACTOR
    return value


def _letters(word: OcrWord) -> int:
    return sum(ch.isalpha() for ch in word.norm)


def analyze_bold(words: list[OcrWord]) -> BoldModel:
    """Порівнює очікуване накреслення з товщиною штриха.

    Слово позначається лише тоді, коли рядок справді змішаний і
    товщина явно по той бік порога. Сумнівна середина не вважається
    браком друку. Слова поза змішаними рядками порівнюються лише з рівнями
    свого текстового поля й того самого кеглю: шапка таблиці іншим шрифтом
    більше не порівнюється зі складом.
    """
    findings: list[tuple[OcrWord, str]] = []
    checked = 0
    ok = 0
    font_known = 0
    # Слова з текстового шару PDF: шрифт відомий точно, міряти штрих не треба.
    for word in words:
        if word.font_bold is None or word.expected_bold is None or _letters(word) < 2:
            continue
        font_known += 1
        checked += 1
        if word.font_bold == word.expected_bold:
            ok += 1
        elif word.expected_bold:
            findings.append((word, "у PDF шрифт звичайний"))
        else:
            findings.append((word, "у PDF шрифт жирний"))

    lines: dict[str, list[OcrWord]] = {}
    for word in words:
        if word.font_bold is not None:
            continue
        if word.expected_bold is None or _stroke_weight(word) is None:
            continue
        if word.conf < 55:
            continue
        if _letters(word) < 3:
            continue
        lines.setdefault(word.line_id, []).append(word)

    reliable_lines = 0
    judged: set[int] = set()
    # Рівні жирного і звичайного окремо для кожного текстового поля.
    regular_by_block: dict[int, list[float]] = {}
    bold_by_block: dict[int, list[float]] = {}

    for line_words in lines.values():
        if len(line_words) < 4:
            continue
        units = [unit for word in line_words if (unit := _stroke_weight(word)) is not None]
        if len(units) < 4:
            continue
        median = statistics.median(units)
        if median <= 0:
            continue
        relative = {id(word): (_stroke_weight(word) or 0.0) / median for word in line_words}

        bold_rels = [relative[id(word)] for word in line_words if word.expected_bold]
        regular_rels = [relative[id(word)] for word in line_words if not word.expected_bold]
        if len(bold_rels) < 1 or len(regular_rels) < 2:
            continue
        bold_med = statistics.median(bold_rels)
        regular_med = statistics.median(regular_rels)
        if bold_med < regular_med * 1.18:
            # На знімку жирне і звичайне майже однієї товщини. Це шум, не брак.
            continue

        reliable_lines += 1
        for word in line_words:
            weight = _stroke_weight(word)
            if weight is None:
                continue
            block = word.block_id
            if word.expected_bold:
                bold_by_block.setdefault(block, []).append(weight)
            else:
                regular_by_block.setdefault(block, []).append(weight)
        for word in line_words:
            judged.add(id(word))
            checked += 1
            rel = relative[id(word)]
            # Середина між групами — не помилка. Лише слово, яке стоїть у чужій групі.
            # Коротке слово і слово з крапкою міряються неточно, тож для них поріг суворіший.
            short = _letters(word) < 4
            if word.expected_bold:
                limit = regular_med * (0.95 if short else 1.02)
                if rel <= limit:
                    findings.append((word, "в еталоні жирне, на макеті штрих як у звичайного тексту"))
                else:
                    ok += 1
            elif rel >= bold_med * (1.08 if short else 1.0):
                findings.append((word, "в еталоні звичайне, на макеті штрих помітно товщий"))
            else:
                ok += 1

    for word in words:
        if id(word) in judged or word.expected_bold is not True or word.font_bold is not None:
            continue
        if word.conf < 70 or _letters(word) < 4:
            continue
        block = word.block_id
        regular_weights = regular_by_block.get(block, [])
        bold_weights = bold_by_block.get(block, [])
        if len(regular_weights) < 4 or len(bold_weights) < 2:
            continue
        regular_level = statistics.median(regular_weights)
        bold_level = statistics.median(bold_weights)
        if regular_level <= 0 or bold_level < regular_level * 1.18:
            continue
        weight = _stroke_weight(word)
        if weight is None:
            continue
        checked += 1
        # Товщина віднесена до висоти букви, тож кегль сам по собі не заважає.
        if weight <= regular_level:
            findings.append((word, "зробіть жирним"))
        else:
            ok += 1

    return BoldModel(
        reliable=reliable_lines > 0 or font_known > 0,
        checked=checked,
        ok=ok,
        findings=findings,
    )


def bold_issues(model: BoldModel) -> list[Issue]:
    issues: list[Issue] = []
    for word, reason in model.findings:
        expected = "жирний шрифт" if word.expected_bold else "звичайний шрифт"
        actual = "звичайний шрифт" if word.expected_bold else "жирний шрифт"
        key = getattr(word, "ref_key", None)
        issues.append(
            Issue(
                kind="bold",
                # Поза змішаним рядком доказ слабший: це місце для погляду, а не вирок.
                severity="warning" if reason == "зробіть жирним" else "critical",
                expected=f"{word.text} ({expected})",
                actual=actual,
                message=(
                    f"Зробіть жирним на макеті: «{word.text}». "
                    "В еталоні це слово жирне, на макеті шрифт звичайний."
                    if word.expected_bold
                    else f"Приберіть жирний шрифт на макеті: «{word.text}». В еталоні воно звичайне."
                ),
                bbox=word.bbox,
                paragraph=key[0] if key else None,
                token_keys=[key] if key else [],
            )
        )
    return issues
