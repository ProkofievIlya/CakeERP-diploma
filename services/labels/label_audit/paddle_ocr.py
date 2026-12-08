"""Розпізнавання PP-OCRv6 (PaddleOCR у форматі ONNX через RapidOCR) для етикеток латиницею.

Навіщо: на німецьких макетах ACME (дрібний текст, кольорова заливка) Tesseract знаходив 56–80 % слів
еталона, PP-OCRv6 — 93–100 % і в 10–20 разів швидше. Моделі (≈ 30 МБ) лежать у самому пакеті rapidocr,
нічого не завантажується з мережі. Кирилиці в словнику PP-OCRv6 немає, тому українські й російські етикетки
читає Tesseract, як і раніше.

Налаштування (змінні оточення):
* LABEL_AUDIT_PADDLE=0 — вимкнути (читатиме Tesseract);
* LABEL_AUDIT_PADDLE_REC_BATCH — скільки рядків розпізнавати разом (типово 6; на Hetzner 1);
* LABEL_AUDIT_PADDLE_SIDE — до скількох пікселів зменшувати довшу сторону для пошуку рядків (типово 3000;
  на сервері з 512 МБ пам'яті — 2000: пам'ять ≈ 0,5 ГБ проти ≈ 0,7 ГБ, слів знаходить на 1–3 % менше).
"""

from __future__ import annotations

import contextlib
import ctypes
import importlib.util
import logging
import os
import threading
from typing import Any

import cv2
import numpy as np

from label_audit.boldness import measure_stroke, measure_weight
from label_audit.models import OcrBlock, OcrWord
from label_audit.textnorm import meaningful_text, normalize_token

log = logging.getLogger(__name__)

BLOCK_ID = 30_000
DEFAULT_SIDE = 3000
MIN_SCORE = 0.5
# Смуга для пошуку рядків: ≈ 0,5 Мп (≈ 90 МБ пам'яті) і перекриття, більше за два рядки дрібного тексту.
STRIP_PIXELS = 500_000
STRIP_OVERLAP = 160
CYRILLIC_LANGUAGES = {"ukr", "rus", "bel", "bul", "srp", "mkd"}

_lock = threading.Lock()
_engine: Any = None


def available() -> bool:
    """Чи встановлено rapidocr з onnxruntime і чи не вимкнено його змінною LABEL_AUDIT_PADDLE=0."""
    if os.environ.get("LABEL_AUDIT_PADDLE", "1").strip() in {"0", "false", "no"}:
        return False
    return importlib.util.find_spec("rapidocr") is not None and importlib.util.find_spec("onnxruntime") is not None


def use_for(languages: str) -> bool:
    """PP-OCRv6 — для етикеток латиницею (німецька, польська, англійська); кирилицю читає Tesseract."""
    wanted = {part.strip() for part in languages.split("+") if part.strip()}
    return bool(wanted) and not (wanted & CYRILLIC_LANGUAGES) and available()


def side() -> int:
    """Найбільша сторона аркуша для пошуку рядків, пікселів."""
    try:
        return max(800, int(os.environ.get("LABEL_AUDIT_PADDLE_SIDE", "") or DEFAULT_SIDE))
    except ValueError:
        return DEFAULT_SIDE


def _threads() -> int:
    """Потоки ONNX Runtime: OMP_NUM_THREADS, якщо задано (на Hetzner 1 — os.cpu_count() бачить усі
    ядра хоста), інакше до 4."""
    value = os.environ.get("OMP_NUM_THREADS", "")
    if value.isdigit() and int(value) > 0:
        return int(value)
    return max(1, min(4, os.cpu_count() or 1))


def rec_batch() -> int:
    """Скільки рядків розпізнавати разом: LABEL_AUDIT_PADDLE_REC_BATCH (на Hetzner 1 — пік пам'яті
    на ≈ 130 МБ менший), типово 6."""
    value = os.environ.get("LABEL_AUDIT_PADDLE_REC_BATCH", "")
    return int(value) if value.isdigit() and int(value) > 0 else 6


def _trim() -> None:
    """Повернути системі пам'ять, звільнену після смуги (glibc тримає її в купі)."""
    with contextlib.suppress(OSError, AttributeError):  # не Linux/glibc
        ctypes.CDLL("libc.so.6").malloc_trim(0)


def _get_engine() -> Any:
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR

        _engine = RapidOCR(
            params={
                "Global.max_side_len": side(),
                "Global.return_word_box": True,
                "Global.log_level": "error",
                "EngineConfig.onnxruntime.intra_op_num_threads": _threads(),
                "Rec.rec_batch_num": rec_batch(),
            }
        )
    return _engine


def _items(line: Any) -> list[tuple[Any, Any, Any]]:
    """Слова рядка RapidOCR. Порожній результат приходить як ("", 1.0, None), а не як кортеж слів."""
    if not line or isinstance(line[0], str):
        return []
    return [item for item in line if len(item) == 3 and item[2] is not None]


def _box(points: Any) -> tuple[int, int, int, int]:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    x, y = int(round(min(xs))), int(round(min(ys)))
    return x, y, max(1, int(round(max(xs))) - x), max(1, int(round(max(ys))) - y)


def _strips(length: int, span: int, overlap: int) -> list[tuple[int, int, int, int]]:
    """Смуги вздовж довшої сторони: (початок, кінець, межа «своїх» слів зліва, справа).

    Слово належить смузі, якщо його центр між межами: так слово з перекриття береться один раз і з тієї
    смуги, де воно ціле (перекриття вдвічі більше за висоту рядка).
    """
    if length <= span:
        return [(0, length, 0, length)]
    step = span - overlap
    starts = list(range(0, length - span, step)) + [length - span]
    # межа між сусідніми смугами — посередині їхнього перекриття
    cuts = [0] + [(starts[i] + span + starts[i + 1]) // 2 for i in range(len(starts) - 1)] + [length]
    return [(start, start + span, cuts[i], cuts[i + 1]) for i, start in enumerate(starts)]


def _read_raw(image: np.ndarray) -> list[tuple[str, float, tuple[int, int, int, int], str]]:
    """Слова (текст, впевненість, рамка в пікселях image, рядок).

    Пошук рядків PP-OCRv6 на 2000 × 800 пікселів бере ≈ 270 МБ, а на сервері лише 512 МБ. Тому аркуш
    зменшується до side() по довшій стороні, як і раніше, але читається смугами по ≈ 0,5 Мп з перекриттям:
    результат той самий, а пам'яті втричі менше.
    """
    height, width = image.shape[:2]
    factor = min(1.0, side() / float(max(height, width)))
    small = cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA) if factor < 1 else image
    tall = small.shape[0] >= small.shape[1]
    across = small.shape[1] if tall else small.shape[0]
    along = small.shape[0] if tall else small.shape[1]
    span = max(STRIP_OVERLAP * 3, STRIP_PIXELS // max(1, across))
    words = []
    engine = _get_engine()
    for strip_index, (start, end, own_from, own_to) in enumerate(_strips(along, span, STRIP_OVERLAP)):
        piece = small[start:end] if tall else small[:, start:end]
        result = engine(np.ascontiguousarray(piece))
        _trim()
        for line_index, line in enumerate(result.word_results or ()):
            for text, score, points in _items(line):
                x, y, w, h = _box(points)
                if tall:
                    y += start
                else:
                    x += start
                centre = (y + h / 2) if tall else (x + w / 2)
                if not own_from <= centre < own_to:
                    continue
                box = (
                    int(round(x / factor)),
                    int(round(y / factor)),
                    max(1, int(round(w / factor))),
                    max(1, int(round(h / factor))),
                )
                words.append((str(text).strip(), float(score), box, f"pp-s{strip_index}-l{line_index}"))
    return words


def read_blocks(image: np.ndarray) -> list[OcrBlock]:
    """Слова аркуша з рамками в пікселях image. Товщина штриха міряється так само, як для Tesseract,
    тож перевірка жирного накреслення працює і для цих слів."""
    with _lock:  # один сеанс onnxruntime на процес: паралельні виклики лише з'їли б пам'ять
        raw = _read_raw(image)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    words: list[OcrWord] = []
    for text, score, box, line_id in raw:
        if score < MIN_SCORE or not meaningful_text(text):
            continue
        norm = normalize_token(text)
        if not norm:
            continue
        x, y, w, h = box
        pad = max(1, int(round(h * 0.25)))
        words.append(
            OcrWord(
                text=text,
                norm=norm,
                conf=round(score * 100, 1),
                bbox=box,
                block_id=BLOCK_ID,
                line_id=line_id,
                stroke=measure_stroke(gray, box),
                weight=measure_weight(gray, (x, y - pad, w, h + pad * 2)),
            )
        )
    log.info("PP-OCRv6: %s слів", len(words))
    return [OcrBlock(BLOCK_ID, words, "paddle")] if words else []
