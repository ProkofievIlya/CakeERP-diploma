"""Робота з еталоном поза звіркою: кілька фото → один файл, розпізнаний еталон → Word.

Технолог фотографує аркуш частинами або кілька сторінок — фото складаються в один PDF
поруч із першим знімком. Розпізнаний скан можна виправити й зберегти у Word: далі
звірка йде з точним текстом і точним жирним.
"""

from __future__ import annotations

import os
import re

from label_audit.models import ReferenceDoc

# Абзац для Word: шматки (текст, жирне) підряд.
Runs = list[tuple[str, bool]]


def _free_path(path: str) -> str:
    stem, ext = os.path.splitext(path)
    counter = 2
    while os.path.exists(path):
        path = f"{stem}_{counter}{ext}"
        counter += 1
    return path


def _base_name(path: str) -> str:
    """«Торт Вишня_еталон (1).jpg» → «Торт Вишня»: назва виробу без позначки еталона."""
    from label_audit.batch import reference_mark_stem

    stem = os.path.splitext(os.path.basename(path))[0]
    stem = re.sub(r"\s*\(\d+\)$", "", stem)
    # Номер сторінки лише з позначкою: «_p1», «стор 2», «page3». «торт Какао 700» лишається.
    stem = re.sub(r"[_\s-]+(?:p|стор\.?|сторінка|page)\s?\d{1,2}$", "", stem, flags=re.IGNORECASE) or stem
    return reference_mark_stem(stem) or stem


def combine_photos(paths: list[str], out_path: str = "") -> str:
    """Кілька фото чи сканів аркуша → один багатосторінковий PDF «<виріб>_еталон.pdf».

    Порядок сторінок — як у списку. Поворот із EXIF телефона враховується.
    """
    import cv2
    from PIL import Image

    from label_audit.ocr_engine import load_bgr

    if not paths:
        raise ValueError("Не вибрано жодного фото.")
    pages: list[Image.Image] = []
    for path in paths:
        for page in load_bgr(path):
            pages.append(Image.fromarray(cv2.cvtColor(page, cv2.COLOR_BGR2RGB)))
    if not pages:
        raise ValueError("Фото не відкрились.")
    if not out_path:
        folder = os.path.dirname(os.path.abspath(paths[0]))
        out_path = _free_path(os.path.join(folder, f"{_base_name(paths[0])}_еталон.pdf"))
    pages[0].save(out_path, "PDF", save_all=True, append_images=pages[1:], resolution=300.0, quality=92)
    return out_path


def reference_runs(document: ReferenceDoc) -> list[Runs]:
    """Абзаци еталона шматками однакової жирності — як їх писати у Word.

    Пробіл між словами жирний лише тоді, коли жирні обидва сусіди.
    """
    paragraphs: list[Runs] = []
    for paragraph in document.paragraphs:
        runs: Runs = []

        def add(text: str, bold: bool, runs: Runs = runs) -> None:
            if runs and runs[-1][1] == bold:
                runs[-1] = (runs[-1][0] + text, bold)
            else:
                runs.append((text, bold))

        previous = None
        for token in paragraph.tokens:
            if previous is not None and not token.glued:
                add(" ", previous.bold and token.bold)
            add(token.text, token.bold)
            previous = token
        if runs:
            paragraphs.append(runs)
    return paragraphs


def write_runs_docx(paragraphs: list[Runs], path: str, title_note: str = "") -> str:
    """Word з абзацами й жирним. Без шапок і приміток: файл одразу годиться як еталон.

    title_note — примітка для людини; кладеться у властивості документа, не в текст,
    щоб не стати «зайвим текстом» еталона.
    """
    import docx
    from docx.shared import Pt

    document = docx.Document()
    style = document.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(11)
    for runs in paragraphs:
        paragraph = document.add_paragraph()
        for text, bold in runs:
            if text:
                run = paragraph.add_run(text)
                run.bold = bool(bold)
    if title_note:
        document.core_properties.comments = title_note
    document.core_properties.title = os.path.splitext(os.path.basename(path))[0]
    document.save(path)
    return path


def corrected_docx_path(scan_path: str) -> str:
    """Куди класти Word розпізнаного скана: «<виріб>.docx» поруч, щоб пара в папці знайшлась сама."""
    folder = os.path.dirname(os.path.abspath(scan_path))
    preferred = os.path.join(folder, _base_name(scan_path) + ".docx")
    if not os.path.exists(preferred):
        return preferred
    return _free_path(os.path.join(folder, _base_name(scan_path) + "_розпізнано.docx"))


def save_reference_docx(document: ReferenceDoc, path: str = "") -> str:
    """Розпізнаний еталон → Word. Повертає шлях."""
    target = path or corrected_docx_path(document.path)
    note = f"Розпізнано з «{os.path.basename(document.path)}». Перевірте текст і жирне перед звіркою."
    return write_runs_docx(reference_runs(document), target, note)
