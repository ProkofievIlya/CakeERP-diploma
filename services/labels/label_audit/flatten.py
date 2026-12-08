"""Кольорове тло → чорні літери на білому (повторне читання і визначення повороту етикеток на заливці)."""

from __future__ import annotations

import cv2
import numpy as np


def flatten_background(image: np.ndarray) -> np.ndarray:
    """Літери — чорним на білому, хоч би яким було тло (бірюзова, червона заливка, візерунок).

    Від кожного пікселя віднімається локальне тло (морфологія ядром, ширшим за штрих). На світлому тлі
    літерами вважається темніше за тло, на темному (білий текст на червоному) — світліше. Далі поріг Оцу:
    пошук полів і Tesseract бачать звичайний аркуш.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    size = max(21, (min(gray.shape[:2]) // 80) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    dark_ink = cv2.subtract(cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel), gray)
    light_ink = cv2.subtract(gray, cv2.morphologyEx(gray, cv2.MORPH_OPEN, kernel))
    ink = np.where(_light_text_map(gray), light_ink, dark_ink)
    del dark_ink, light_ink
    ink = cv2.normalize(ink, None, 0, 255, cv2.NORM_MINMAX)
    _, flat = cv2.threshold(255 - ink, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return cv2.cvtColor(flat, cv2.COLOR_GRAY2BGR)


def _light_text_map(gray: np.ndarray) -> np.ndarray:
    """Де текст світліший за тло (білий на червоному): там помітних світлих відхилень від тла більше,
    ніж темних. Рахується на зменшеній копії, далі розтягується до розміру макета."""
    height, width = gray.shape[:2]
    scale = min(1.0, 1500 / max(height, width))
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    background = cv2.medianBlur(small, 31).astype(np.int16)
    deviation = small.astype(np.int16) - background
    window = (41, 41)
    light = cv2.blur((deviation > 40).astype(np.float32), window)
    dark = cv2.blur((deviation < -40).astype(np.float32), window)
    mask = (light > dark).astype(np.uint8)
    return cv2.resize(mask, (width, height), interpolation=cv2.INTER_NEAREST).astype(bool)
