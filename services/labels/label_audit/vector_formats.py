"""Векторні макети дизайнерів (AI, EPS, SVG) → PDF, з яким уміє працювати рушій.

* AI зі «Сумісністю з PDF» (типове збереження Illustrator) — це вже PDF: файл лише дістає розширення .pdf.
* EPS і старі AI без PDF — через Ghostscript (`-dSAFER`: файл не може читати чи писати інші файли).
* SVG — через rsvg-convert у PDF: живий текст лишається текстом, і звірка бере слова з текстового шару.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

VECTOR_EXTENSIONS = {".ai", ".eps", ".ps", ".svg"}
TIMEOUT_S = 180


class VectorFormatError(ValueError):
    """Файл не вдалося перетворити (зіпсований, інший формат або немає конвертера)."""


def is_vector(path: str | Path) -> bool:
    """Чи треба файл перетворити на PDF перед перевіркою."""
    return Path(path).suffix.lower() in VECTOR_EXTENSIONS


def _run(command: list[str], name: str) -> None:
    tool = shutil.which(command[0])
    if tool is None:
        raise VectorFormatError(f"Файл «{name}»: на сервері немає {command[0]}, збережіть макет як PDF.")
    try:
        done = subprocess.run([tool, *command[1:]], capture_output=True, timeout=TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired as exc:
        raise VectorFormatError(f"Файл «{name}» перетворюється на PDF надто довго.") from exc
    if done.returncode != 0:
        raise VectorFormatError(f"Файл «{name}» не вдалося прочитати: збережіть макет як PDF.")


def converted_name(name: str) -> str:
    """Як зветься файл після перетворення: «торт.ai» → «торт.pdf»."""
    return Path(name).stem + ".pdf"


def convert(source: Path, folder: Path) -> Path:
    """Перетворити source на PDF у folder під назвою converted_name; оригінал не змінюється."""
    target = folder / converted_name(source.name)
    ext = source.suffix.lower()
    with source.open("rb") as handle:
        head = handle.read(1024)
    if ext == ".ai" and head.startswith(b"%PDF"):
        try:
            target.symlink_to(source.resolve())
        except OSError:
            shutil.copyfile(source, target)
        return target
    if ext in {".ai", ".eps", ".ps"}:
        if b"%!PS" not in head:
            raise VectorFormatError(
                f"Файл «{source.name}» без PDF-вмісту: в Illustrator збережіть його з «Створити PDF-сумісний файл» "
                "або експортуйте в PDF."
            )
        _run(
            [
                "gs",
                "-q",
                "-dSAFER",
                "-dBATCH",
                "-dNOPAUSE",
                "-dEPSCrop",
                "-sDEVICE=pdfwrite",
                f"-sOutputFile={target}",
                str(source),
            ],
            source.name,
        )
    elif ext == ".svg":
        _run(["rsvg-convert", "-f", "pdf", "-o", str(target), str(source)], source.name)
    else:
        raise VectorFormatError(f"Файл «{source.name}»: формат {ext} не підтримується.")
    if not target.is_file() or target.stat().st_size == 0:
        raise VectorFormatError(f"Файл «{source.name}» не вдалося перетворити на PDF.")
    return target
