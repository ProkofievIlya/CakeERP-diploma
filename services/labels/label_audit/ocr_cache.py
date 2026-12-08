"""Повторне читання того самого файлу макета бере вже готовий текст.

Ключ — відбиток файлу, мови й версія читання. Після зміни розпізнавання
версію піднімають, і старий текст не підставляється.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from label_audit.models import OcrBlock, OcrWord
from label_audit.prefs import app_home

# Підняти, коли зміниться саме читання макета. Інакше кеш віддасть старі слова.
# 3: старі записи могли бути неповними, якщо комп’ютер засинав посеред читання.
OCR_CACHE_VERSION = 3


def load_blocks(
    image_digest: str,
    languages: str,
    search_rotations: bool,
    quarter_turns: int = 0,
    variant: str = "",
) -> list[OcrBlock] | None:
    path = _path(image_digest, languages, search_rotations, quarter_turns, variant)
    if not os.path.isfile(path):
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("version") != OCR_CACHE_VERSION:
        return None
    blocks: list[OcrBlock] = []
    for raw in data.get("blocks", []):
        if not isinstance(raw, dict):
            continue
        words = []
        for item in raw.get("words", []):
            if not isinstance(item, dict) or "text" not in item:
                continue
            box = item.get("bbox") or [0, 0, 1, 1]
            words.append(
                OcrWord(
                    text=str(item["text"]),
                    norm=str(item.get("norm", "")),
                    conf=float(item.get("conf", 0)),
                    bbox=(int(box[0]), int(box[1]), int(box[2]), int(box[3])),
                    block_id=int(item.get("block_id", 0)),
                    line_id=str(item.get("line_id", "")),
                    stroke=item.get("stroke"),
                    weight=item.get("weight"),
                    font_bold=item.get("font_bold"),
                )
            )
        if words:
            blocks.append(OcrBlock(int(raw.get("block_id", 0)), words, str(raw.get("origin", ""))))
    return blocks or None


def store_blocks(
    image_digest: str,
    languages: str,
    search_rotations: bool,
    blocks: list[OcrBlock],
    quarter_turns: int = 0,
    variant: str = "",
) -> None:
    if not blocks:
        return
    payload = {
        "version": OCR_CACHE_VERSION,
        "blocks": [
            {
                "block_id": block.block_id,
                "origin": block.origin,
                "words": [
                    {
                        "text": word.text,
                        "norm": word.norm,
                        "conf": word.conf,
                        "bbox": list(word.bbox),
                        "block_id": word.block_id,
                        "line_id": word.line_id,
                        "stroke": word.stroke,
                        "weight": word.weight,
                        "font_bold": word.font_bold,
                    }
                    for word in block.words
                ],
            }
            for block in blocks
        ],
    }
    path = _path(image_digest, languages, search_rotations, quarter_turns, variant)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)


def _path(
    image_digest: str,
    languages: str,
    search_rotations: bool,
    quarter_turns: int = 0,
    variant: str = "",
) -> str:
    folder = app_home() / "ocr-cache"
    stamp = "rot" if search_rotations else "flat"
    safe_lang = languages.replace("+", "-")
    turn = "" if quarter_turns % 4 == 0 else f"-q{quarter_turns % 4}"
    extra = f"-{variant}" if variant else ""
    return str(folder / f"v{OCR_CACHE_VERSION}-{image_digest[:24]}-{safe_lang}-{stamp}{turn}{extra}.json")
