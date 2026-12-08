"""Форма знаків, які Tesseract на дрібному кеглі плутає.

Плюс-мінус має вигляд хреста й окремої риски під ним.
Українська «ґ» — це «г» з коротким штрихом угорі праворуч.
"""

from __future__ import annotations

import cv2
import numpy as np


def crop_contains_plusminus(image_bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> bool:
    gray = _gray_crop(image_bgr, bbox, pad_x=0.8, pad_y=0.9, scale=5.0)
    if gray is None:
        return False
    for band in _text_bands(gray):
        if _band_has_plusminus(band):
            return True
    return False


def _band_has_plusminus(band: np.ndarray) -> bool:
    ink = _ink(band)
    height, width = ink.shape
    # Вузьке вікно ловить «6±2», коли знак вужчий за рядок; широке — коли він на всю висоту.
    for fraction in (0.42, 0.5):
        window = max(12, int(height * fraction))
        step = max(2, window // 6)
        for left in range(0, max(1, width - window), step):
            roi = ink[:, left : left + window]
            rows = np.where(roi.any(axis=1))[0]
            if len(rows) < 12:
                continue
            if _is_plusminus(roi[rows[0] : rows[-1] + 1]):
                return True
    return False


def crop_contains_ghe_upturn(image_bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> bool:
    gray = _gray_crop(image_bgr, bbox, pad_x=2.4, pad_y=1.2, scale=5.0)
    if gray is None:
        return False
    for band in _text_bands(gray):
        ink = _ink(band)
        count, labels, stats, _centroids = cv2.connectedComponentsWithStats(ink, 8)
        for index in range(1, count):
            x, y, width, height, area = stats[index]
            if area < 40 or height < 16 or width < 6:
                continue
            roi = ink[y : y + height, x : x + width]
            if _has_ghe_upturn(roi):
                return True
    return False


def _gray_crop(image, bbox, pad_x: float, pad_y: float, scale: float) -> np.ndarray | None:
    height, width = image.shape[:2]
    x, y, w, h = bbox
    if w < 4 or h < 4:
        return None
    px, py = int(w * pad_x), int(h * pad_y)
    x0, y0 = max(0, x - px), max(0, y - py)
    x1, y1 = min(width, x + w + px), min(height, y + h + py)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    crop = image[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    return cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def _ink(gray: np.ndarray) -> np.ndarray:
    return cv2.threshold(gray, 175, 255, cv2.THRESH_BINARY_INV)[1]


def _text_bands(gray: np.ndarray) -> list[np.ndarray]:
    mask = gray < 165
    rows = np.where(mask.sum(axis=1) > 8)[0]
    if len(rows) == 0:
        return []
    breaks = np.where(np.diff(rows) > 2)[0]
    starts = [int(rows[0])] + [int(rows[i + 1]) for i in breaks]
    ends = [int(rows[i]) for i in breaks] + [int(rows[-1])]
    bands = []
    for start, end in zip(starts, ends):
        if end - start < 8:
            continue
        bands.append(gray[max(0, start - 1) : end + 2])
    return bands


def _glyphs(band: np.ndarray) -> list[np.ndarray]:
    ink = _ink(band)
    columns = ink.sum(axis=0)
    glyphs = []
    inside = False
    start = 0
    for index, value in enumerate(columns):
        if value > 160 and not inside:
            start = index
            inside = True
        elif value <= 160 and inside:
            glyphs.append((start, index))
            inside = False
    if inside:
        glyphs.append((start, len(columns)))
    rois = []
    for left, right in glyphs:
        if right - left < 6:
            continue
        roi = ink[:, left:right]
        ys = np.where(roi.any(axis=1))[0]
        if len(ys) < 12:
            continue
        rois.append(roi[ys[0] : ys[-1] + 1])
    return rois


def _is_plusminus(roi: np.ndarray) -> bool:
    """Хрест і окрема нижня риска. Цифра 2 дає риску лише біля основи."""
    height, width = roi.shape
    if height < 16 or not 0.58 < width / height < 1.05:
        return False
    fill = (roi > 0).mean(axis=1)
    top = float(fill[: max(1, height // 4)].mean())
    if not 0.08 <= top <= 0.36:
        return False
    strong = np.where(fill > 0.72)[0]
    if len(strong) < 2:
        return False
    clusters: list[tuple[int, int]] = []
    start = previous = int(strong[0])
    for raw in strong[1:]:
        index = int(raw)
        if index > previous + 1:
            clusters.append((start, previous))
            start = index
        previous = index
    clusters.append((start, previous))
    if len(clusters) < 2:
        return False
    middle = any(height * 0.15 <= (a + b) / 2 <= height * 0.75 for a, b in clusters)
    bottom = any((a + b) / 2 >= height * 0.7 for a, b in clusters)
    gap_start = clusters[-2][1] + 1
    gap_end = clusters[-1][0]
    if gap_end <= gap_start:
        return False
    thin_gap = float(fill[gap_start:gap_end].min()) < 0.55
    return middle and bottom and thin_gap


def crop_contains_breve(image_bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> bool:
    """Короткий штрих над літерою: так «й» відрізняється від «и».

    Знак відділений від літери просвітом, тому його не можна відрізати разом із рядком.
    """
    gray = _gray_crop(image_bgr, bbox, pad_x=0.5, pad_y=0.8, scale=5.0)
    if gray is None:
        return False
    return _band_has_mark(gray, marks_needed=1)


def crop_contains_diaeresis(image_bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> bool:
    """Две точки над буквой: так «ї» отличается от «і»."""
    gray = _gray_crop(image_bgr, bbox, pad_x=0.5, pad_y=0.8, scale=5.0)
    if gray is None:
        return False
    return _band_has_mark(gray, marks_needed=2)


def crop_contains_ukrainian_ye(image_bgr: np.ndarray, bbox: tuple[int, int, int, int]) -> bool:
    """«є»: середина відкрита праворуч, поперечка не доходить до правого краю."""
    gray = _gray_crop(image_bgr, bbox, pad_x=0.5, pad_y=0.8, scale=5.0)
    if gray is None:
        return False
    for band in _text_bands(gray):
        ink = _ink(band)
        count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(ink, 8)
        for index in range(1, count):
            x, y, width, height, area = stats[index]
            if area < 40 or height < 16 or width < 8:
                continue
            roi = ink[y : y + height, x : x + width]
            if _has_ukrainian_ye(roi):
                return True
    return False


def _band_has_mark(band: np.ndarray, marks_needed: int) -> bool:
    ink = _ink(band)
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(ink, 8)
    comps = []
    for index in range(1, count):
        x, y, width, height, area = [int(value) for value in stats[index]]
        if area < 8 or height < 2 or width < 2:
            continue
        comps.append((x, y, width, height, area))
    if len(comps) < marks_needed + 1:
        return False
    tallest = max(item[3] for item in comps)
    bodies = [item for item in comps if item[3] >= tallest * 0.62 and item[4] >= 30]
    marks = [item for item in comps if item not in bodies and item[3] <= tallest * 0.38]
    for body in bodies:
        above = []
        bx, by, bw, bh, _area = body
        for mark in marks:
            mx, my, mw, mh, _mark_area = mark
            if my + mh > by + max(2, bh * 0.08):
                continue
            if by - (my + mh) > bh * 0.55:
                continue
            center = mx + mw / 2
            # У «ї» точки ширші за тонку ніжку, у «й» штрих лежить над широкою буквою.
            if not (bx - bw * 0.9 <= center <= bx + bw + bw * 0.9):
                continue
            if not (max(4, bw * 0.08) <= mw <= max(bw * 1.3, bh * 0.45)):
                continue
            above.append(mark)
        if marks_needed == 1 and len(above) == 1:
            return True
        if marks_needed == 2 and _two_dots(above, bw):
            return True
    return False


def _two_dots(marks: list[tuple[int, int, int, int, int]], body_width: int) -> bool:
    ordered = sorted(marks)
    for left, right in zip(ordered, ordered[1:]):
        gap = right[0] - (left[0] + left[2])
        similar = abs(left[3] - right[3]) <= max(left[3], right[3], 2)
        if similar and 0 <= gap <= max(12, body_width * 1.5):
            return True
    return False


def _has_ukrainian_ye(roi: np.ndarray) -> bool:
    height, width = roi.shape
    if height < 18 or width < 10 or not 0.4 < width / height < 1.2:
        return False
    right = roi[:, int(width * 0.78) :]
    if right.size == 0:
        return False
    third = max(1, right.shape[0] // 3)
    top = float((right[:third] > 0).mean())
    mid = float((right[third : 2 * third] > 0).mean())
    bottom = float((right[2 * third :] > 0).mean())
    left = float((roi[:, : max(1, width // 3)] > 0).mean())
    bar_rows = roi[int(height * 0.40) : int(height * 0.60), : int(width * 0.62)]
    bar = float((bar_rows > 0).mean()) if bar_rows.size else 0.0
    return top > 0.12 and bottom > 0.12 and mid < 0.06 and left > 0.12 and bar > 0.1


def _has_ghe_upturn(roi: np.ndarray) -> bool:
    """Короткий штрих лише праворуч над основним тілом літери."""
    height, width = roi.shape
    if height < 18 or width < 8:
        return False
    top_h = max(2, height // 6)
    top = roi[:top_h]
    left = float((top[:, : width // 2] > 0).mean())
    right = float((top[:, width // 2 :] > 0).mean())
    body = float((roi[top_h:] > 0).mean())
    return left < 0.1 and right > 0.22 and body > 0.1
