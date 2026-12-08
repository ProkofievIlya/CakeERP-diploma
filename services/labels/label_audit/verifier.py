"""Друга перевірка спірних місць за формою знака й за вже прочитаним текстом.

Знімає червону рамку лише тоді, коли фрагмент на макеті підтверджено:
плюс-мінус видно як хрест із рискою, «ґ» — зі штрихом угорі,
а «зникла» фраза насправді є серед прочитаних слів.
"""

from __future__ import annotations

import re

from label_audit.glyphs import (
    crop_contains_breve,
    crop_contains_diaeresis,
    crop_contains_ghe_upturn,
    crop_contains_plusminus,
)
from label_audit.models import Issue, OcrBlock, OcrWord
from label_audit.textnorm import normalize_token, similarity


def verify_issues(issues: list[Issue], blocks: list[OcrBlock], image) -> list[Issue]:
    words = [word for block in blocks for word in block.words]
    kept: list[Issue] = []
    for issue in issues:
        if _false_missing(issue, words):
            continue
        if _false_plusminus(issue, image, words):
            continue
        if _false_ghe(issue, image):
            continue
        if _false_ukrainian_mark(issue, image):
            continue
        kept.append(issue)
    return kept


def _false_missing(issue: Issue, words: list[OcrWord]) -> bool:
    if issue.kind != "missing":
        return False
    tokens = [normalize_token(piece) for piece in re.split(r"\s+", issue.expected)]
    tokens = [token for token in tokens if len(token) >= 2]
    if not tokens:
        return False
    if len(tokens) == 1:
        return any(word.norm == tokens[0] or similarity(word.norm, tokens[0]) >= 0.86 for word in words)
    lines = _reading_lines(words)
    window = max(3, len(tokens) // 5 + 2)
    heights = [word.bbox[3] for word in words if word.bbox[3] > 4]
    typical = sorted(heights)[len(heights) // 2] if heights else 18
    span_limit = max(typical * 4, window * typical * 2.2)
    for start in range(len(lines)):
        origin_y = lines[start][0].bbox[1]
        chunk: list[OcrWord] = []
        for line in lines[start : start + window]:
            if line[0].bbox[1] - origin_y > span_limit:
                break
            chunk.extend(line)
        if _phrase_covered(tokens, chunk):
            return True
    return False


def _reading_lines(words: list[OcrWord]) -> list[list[OcrWord]]:
    ordered = sorted(words, key=lambda word: (word.bbox[1], word.bbox[0]))
    lines: list[list[OcrWord]] = []
    for word in ordered:
        if lines and word.bbox[1] - lines[-1][-1].bbox[1] <= max(18, lines[-1][-1].bbox[3] * 0.85):
            lines[-1].append(word)
        else:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda word: word.bbox[0])
    return lines


def _phrase_covered(tokens: list[str], words: list[OcrWord]) -> bool:
    norms = [word.norm for word in words]
    found = 0
    cursor = 0
    for token in tokens:
        while cursor < len(norms):
            current = norms[cursor]
            cursor += 1
            if current == token or similarity(current, token) >= 0.86:
                found += 1
                break
    return found / len(tokens) >= 0.8


def _false_plusminus(issue: Issue, image, words: list[OcrWord]) -> bool:
    if "±" not in issue.expected or image is None:
        return False
    boxes = []
    if issue.bbox is not None:
        boxes.append(issue.bbox)
    if issue.kind == "missing":
        for word in words:
            if re.search(r"622|6\s*[=+\-#*]\s*2", word.text):
                boxes.append(word.bbox)
    return any(crop_contains_plusminus(image, box) for box in boxes[:6])


def _false_ukrainian_mark(issue: Issue, image) -> bool:
    """Знак на макеті є, OCR його загубив. Зворотна підміна лишається розбіжністю."""
    if issue.bbox is None or image is None or issue.kind == "missing":
        return False
    expected = issue.expected.casefold()
    actual = issue.actual.casefold()
    if similarity(normalize_token(issue.expected), normalize_token(issue.actual)) < 0.72:
        return False
    if "й" in expected and "й" not in actual and crop_contains_breve(image, issue.bbox):
        return True
    if "ї" in expected and "ї" not in actual and crop_contains_diaeresis(image, issue.bbox):
        return True
    return False


def _false_ghe(issue: Issue, image) -> bool:
    if issue.bbox is None or image is None:
        return False
    if "ґ" not in issue.expected.casefold():
        return False
    return crop_contains_ghe_upturn(image, issue.bbox)
