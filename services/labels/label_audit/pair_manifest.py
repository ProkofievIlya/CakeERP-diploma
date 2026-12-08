"""Явні пари макет+еталон у папці (файл pairs.json)."""

from __future__ import annotations

import json
import os
import re

MANIFEST_NAMES = ("pairs.json", "пари.json")

_REPORT_REF = re.compile(r"^звірка_\d", re.IGNORECASE)


def reference_ignored(name: str) -> bool:
    """Протоколи і збережені звірки не є еталоном."""
    low = name.casefold()
    if low.startswith("звірка_") or low.startswith("зведення_"):
        return True
    if "повна_звірка" in low or "часткова_звірка" in low:
        return True
    if _REPORT_REF.match(name):
        return True
    if low in {"pairs.json", "пари.json"} or low.startswith("benchmark_report"):
        return True
    return False


def load_manifest_pairs(folder: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Читає pairs.json: список {image, reference} → повні шляхи."""
    path = None
    for name in MANIFEST_NAMES:
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate):
            path = candidate
            break
    if path is None:
        return [], []
    notes: list[str] = []
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        return [], [f"Не прочитано {os.path.basename(path)}: {exc}"]
    items = payload.get("pairs", payload) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return [], [f"У «{os.path.basename(path)}» очікується список pairs."]
    pairs: list[tuple[str, str]] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            notes.append(f"Рядок {index} у pairs.json пропущено (не об'єкт).")
            continue
        image_name = str(item.get("image", "")).strip()
        ref_name = str(item.get("reference", "")).strip()
        if not image_name or not ref_name:
            notes.append(f"Рядок {index}: потрібні image та reference.")
            continue
        image_path = os.path.join(folder, image_name)
        ref_path = os.path.join(folder, ref_name)
        if not os.path.isfile(image_path):
            notes.append(f"Немає макета «{image_name}» (pairs.json).")
            continue
        if not os.path.isfile(ref_path):
            notes.append(f"Немає еталона «{ref_name}» (pairs.json).")
            continue
        if reference_ignored(ref_name):
            notes.append(f"«{ref_name}» — це протокол, не еталон.")
            continue
        pairs.append((image_path, ref_path))
    return pairs, notes
