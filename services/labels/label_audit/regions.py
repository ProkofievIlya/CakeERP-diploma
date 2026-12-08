"""Область «читати тільки тут» для конкретного файлу макета.

Друкарський аркуш часто містить кілька етикеток, штамп друкарні і шкали кольорів.
Виділена область звужує читання до потрібної етикетки. Для PDF ця область ще й
рендериться з вектора у високій роздільності, тож дрібний склад читається чіткіше.

Координати — частки аркуша ДО повороту (як у файлі), прив’язка — до відбитка файлу.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from label_audit.prefs import app_home

_MIN_SIDE = 0.02


def _path(image_digest: str) -> str:
    folder = app_home() / "regions"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / f"{image_digest[:40]}.json")


def region_acceptable(region: tuple[float, float, float, float]) -> bool:
    x, y, w, h = region
    if w < _MIN_SIDE or h < _MIN_SIDE:
        return False
    return x >= -0.001 and y >= -0.001 and x + w <= 1.001 and y + h <= 1.001


def load_region(image_digest: str) -> tuple[float, float, float, float] | None:
    if not image_digest:
        return None
    path = _path(image_digest)
    if not os.path.isfile(path):
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        region = (float(data["x"]), float(data["y"]), float(data["w"]), float(data["h"]))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    return region if region_acceptable(region) else None


def save_region(image_digest: str, region: tuple[float, float, float, float]) -> bool:
    if not image_digest or not region_acceptable(region):
        return False
    x, y, w, h = region
    with open(_path(image_digest), "w", encoding="utf-8") as handle:
        json.dump({"x": x, "y": y, "w": w, "h": h}, handle)
    return True


def clear_region(image_digest: str) -> None:
    if not image_digest:
        return
    path = _path(image_digest)
    if os.path.isfile(path):
        os.remove(path)
