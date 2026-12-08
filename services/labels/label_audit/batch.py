"""Пари «макет + еталон» в одній папці: за назвою або pairs.json."""

from __future__ import annotations

import os
import re

from label_audit.models import BatchLine
from label_audit.pair_manifest import load_manifest_pairs, reference_ignored

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".pdf"}
# Еталон-документ: текст із Word, RTF тощо.
REFERENCE_TEXT_EXTENSIONS = {".docx", ".txt", ".text", ".rtf", ".odt", ".html", ".htm"}
# Еталон може бути й PDF чи картинкою (скан, фото). Макет — теж картинка чи PDF, тому в
# папці еталон-картинку видає слово в кінці імені: «Торт Вишня_еталон.jpg».
REFERENCE_SCAN_EXTENSIONS = set(IMAGE_EXTENSIONS)
REFERENCE_EXTENSIONS = REFERENCE_TEXT_EXTENSIONS | REFERENCE_SCAN_EXTENSIONS

_REFERENCE_MARK = re.compile(
    r"[\s_\-.(\[]*(?:еталон|эталон|оригінал|оригинал|original|reference|ref)[\s)\]]*$",
    re.IGNORECASE,
)


def reference_mark_stem(stem: str) -> str | None:
    """«Торт Вишня_еталон» → «Торт Вишня». None — у назві немає позначки еталона."""
    match = _REFERENCE_MARK.search(stem)
    if match is None or match.start() == 0:
        return None
    return stem[: match.start()].rstrip(" _-.")


def is_marked_reference(path: str) -> bool:
    """Картинка чи PDF, яку назва позначає як еталон, а не макет."""
    stem, ext = os.path.splitext(os.path.basename(path))
    return ext.lower() in REFERENCE_SCAN_EXTENSIONS and reference_mark_stem(stem) is not None


def pair_jobs(folder: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Список пар і зауваження про файли без пари.

    Спершу читається pairs.json, далі пари з однаковою
    назвою файлу без розширення. Протоколи «Звірка_*» не вважаються еталоном.
    """
    notes: list[str] = []
    pairs: list[tuple[str, str]] = []
    used_images: set[str] = set()
    used_refs: set[str] = set()

    manifest_pairs, manifest_notes = load_manifest_pairs(folder)
    notes.extend(manifest_notes)
    for image_path, ref_path in manifest_pairs:
        pairs.append((image_path, ref_path))
        used_images.add(os.path.normcase(image_path))
        used_refs.add(os.path.normcase(ref_path))

    images: dict[str, str] = {}
    references: dict[str, str] = {}
    scans: dict[str, str] = {}
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        stem, ext = os.path.splitext(name)
        key = stem.casefold()
        ext_l = ext.lower()
        marked = reference_mark_stem(stem) if ext_l in REFERENCE_SCAN_EXTENSIONS else None
        if marked is not None:
            # Скан чи PDF еталона: «Торт_еталон.jpg» до макета «Торт.pdf». Word з тією ж
            # назвою точніший, тому скан береться, лише якщо Word немає.
            if reference_ignored(name) or os.path.normcase(path) in used_refs:
                continue
            scans.setdefault(marked.casefold(), path)
        elif ext_l in IMAGE_EXTENSIONS and key not in images:
            if os.path.normcase(path) not in used_images:
                images[key] = path
        elif ext_l in REFERENCE_TEXT_EXTENSIONS and key not in references:
            if reference_ignored(name):
                continue
            if os.path.normcase(path) not in used_refs:
                references[key] = path
    for key, path in scans.items():
        references.setdefault(key, path)

    for key in sorted(images):
        if key in references:
            pairs.append((images[key], references[key]))

    paired_image_keys = {os.path.normcase(p[0]) for p in pairs}
    paired_ref_keys = {os.path.normcase(p[1]) for p in pairs}
    for path in images.values():
        if os.path.normcase(path) not in paired_image_keys:
            notes.append(f"Немає еталона для «{os.path.basename(path)}».")
    for path in references.values():
        if os.path.normcase(path) not in paired_ref_keys:
            notes.append(f"Немає макета для «{os.path.basename(path)}».")
    return pairs, notes


def batch_rank(line: BatchLine) -> tuple:
    """Черга зміни: спершу збій перевірки і брак, потім найбільше «подивитись»."""
    title = line.verdict or ""
    if title.startswith("помилка"):
        group = 0
    elif title == "БРАК":
        group = 1
    elif title == "Є ЗАУВАЖЕННЯ":
        group = 2
    else:
        group = 3
    return (group, -(line.warning or 0), line.name.casefold())
