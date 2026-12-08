"""Зони «не читати»: штамп друкарні, позначка «Макет», службові поля аркуша.

Координати — частки аркуша, тому та сама рамка підходить для повторної перевірки
цього еталона. Рамку понад 8% аркуша не приймаємо: нею не можна закрити склад.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from label_audit.models import OcrBlock, OcrWord
from label_audit.prefs import app_home

_MAX_FRACTION = 0.08
_MAX_ZONES = 8


def _path(reference_digest: str) -> str:
    folder = app_home() / "zones"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / f"{reference_digest}.json")


def load_zones(reference_digest: str) -> list[tuple[float, float, float, float]]:
    path = _path(reference_digest)
    if not os.path.isfile(path):
        return []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    zones = []
    for item in data.get("zones", []) if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        zone = (float(item.get("x", 0)), float(item.get("y", 0)), float(item.get("w", 0)), float(item.get("h", 0)))
        if zone_acceptable(zone):
            zones.append(zone)
    return zones[:_MAX_ZONES]


def add_zone(reference_digest: str, zone: tuple[float, float, float, float]) -> bool:
    if not zone_acceptable(zone):
        return False
    zones = load_zones(reference_digest)
    if len(zones) >= _MAX_ZONES:
        return False
    zones.append(zone)
    _write(reference_digest, zones)
    return True


def clear_zones(reference_digest: str) -> None:
    path = _path(reference_digest)
    if os.path.isfile(path):
        os.remove(path)


def zone_acceptable(zone: tuple[float, float, float, float]) -> bool:
    x, y, w, h = zone
    if w <= 0.005 or h <= 0.005:
        return False
    if x < -0.001 or y < -0.001 or x + w > 1.001 or y + h > 1.001:
        return False
    return w * h <= _MAX_FRACTION


def _write(reference_digest: str, zones: list[tuple[float, float, float, float]]) -> None:
    payload = {"zones": [{"x": x, "y": y, "w": w, "h": h} for x, y, w, h in zones]}
    with open(_path(reference_digest), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def words_outside_zones(
    blocks: list[OcrBlock],
    zones: list[tuple[float, float, float, float]],
    image_size: tuple[int, int],
) -> list[OcrBlock]:
    """Слова, чий центр потрапив у зону, у звірку не йдуть. Решта аркуша читається як раніше."""
    if not zones:
        return blocks
    width, height = image_size
    if width <= 0 or height <= 0:
        return blocks
    kept: list[OcrBlock] = []
    for block in blocks:
        words = [word for word in block.words if not _inside(word, zones, width, height)]
        if words:
            kept.append(OcrBlock(block.block_id, words, block.origin))
    return kept


def _inside(word: OcrWord, zones, width: int, height: int) -> bool:
    x, y, w, h = word.bbox
    cx = (x + w / 2) / width
    cy = (y + h / 2) / height
    for zx, zy, zw, zh in zones:
        if zx <= cx <= zx + zw and zy <= cy <= zy + zh:
            return True
    return False
