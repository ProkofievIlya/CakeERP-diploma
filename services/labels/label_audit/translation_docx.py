"""Word-файл із перекладом етикетки: оригінал і українською поруч.

Для одного макета — один .docx у «Переклад/РРРР-ММ-ДД» поруч із макетом.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from label_audit.label_text import SECTION_TITLES, LabelText, TextBlock, extract_text
from label_audit.translator import GOOD, WEAK, LabelTranslator, Segment, TranslatedBlock, overall_quality, quality_label

log = logging.getLogger("label_audit.translation_docx")

_ORDER = ["name", "other", "ingredients", "allergens", "nutrition", "storage", "weight", "producer"]


def _caps_title(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and len(text.split()) <= 3 and all(not c.islower() for c in letters)


def _below(prev: TextBlock, nxt: TextBlock, gap: float) -> bool:
    """nxt — наступний рядок під prev: той самий поворот, перекриття по горизонталі, малий проміжок."""
    if prev.turns != nxt.turns or prev.turns != 0:
        return False
    px, py, pw, ph = prev.box
    nx, ny, nw, nh = nxt.box
    if not (ph and nh and pw and nw):
        return False
    overlap = min(px + pw, nx + nw) - max(px, nx)
    return -0.3 * ph <= ny - (py + ph) <= gap * max(ph, nh) and overlap > 0.3 * min(pw, nw)


def _joinable(prev: TextBlock, nxt: TextBlock) -> bool:
    """nxt продовжує prev: OCR розрізав речення чи назву на рядки."""
    if prev.table or nxt.table:
        return False
    if prev.text.rstrip().endswith((",", ":", "(", "-", "–")):
        general = {"name", "other"}
        if prev.section not in general and nxt.section not in general and prev.section != nxt.section:
            return False  # «Склад: …,» не продовжується реченням про алергени чи зберігання
        return _below(prev, nxt, 1.6)
    # Назва ВЕЛИКИМИ у два рядки («CHOCOLATE» / «CAKE»).
    if prev.section in {"name", "other"} and nxt.section in {"name", "other"} and _caps_title(prev.text) and _caps_title(nxt.text):
        return _below(prev, nxt, 1.3)
    return False


def merge_split_blocks(blocks: list[TextBlock]) -> list[TextBlock]:
    """Зшиває розрізані OCR блоки: «Zutaten: Zucker,» + «WEIZENMEHL, …», «CIASTO» + «CZEKOLADOWE».

    Продовження шукається не лише в наступному блоці: порядок блоків OCR не завжди збігається з рядками.
    """
    rest = list(blocks)
    out: list[TextBlock] = []
    while rest:
        block = rest.pop(0)
        while True:
            # Найближчий рядок під блоком, а не перший підхожий у списку OCR.
            found = [i for i, other in enumerate(rest) if _joinable(block, other)]
            if not found:
                break
            match = min(found, key=lambda i: rest[i].box[1] - (block.box[1] + block.box[3]))
            other = rest.pop(match)
            section = block.section
            if block.section in {"name", "other"} and other.section not in {"name", "other"}:
                section = other.section
            x0, y0 = min(block.box[0], other.box[0]), min(block.box[1], other.box[1])
            x1 = max(block.box[0] + block.box[2], other.box[0] + other.box[2])
            y1 = max(block.box[1] + block.box[3], other.box[1] + other.box[3])
            block = TextBlock(
                f"{block.text.rstrip()} {other.text.lstrip()}", section, (x0, y0, x1 - x0, y1 - y0), block.turns,
                min(block.confidence, other.confidence),
            )
        out.append(block)
    return out


def translate_label(label: LabelText, translator: LabelTranslator | None = None) -> tuple[list[TranslatedBlock], LabelTranslator]:
    translator = translator or LabelTranslator(label.language)
    if label.source == "ocr":
        label.blocks = merge_split_blocks(label.blocks)
    blocks = [translator.translate_block(b.section, b.text, b.table) for b in label.blocks]
    return blocks, translator


def output_path(layout_path: str, folder: str = "") -> str:
    when = datetime.now()
    base = folder or os.path.dirname(os.path.abspath(layout_path))
    day = os.path.join(base, "Переклад", when.strftime("%Y-%m-%d"))
    os.makedirs(day, exist_ok=True)
    product = re.sub(r"[^\w\-]+", "_", os.path.splitext(os.path.basename(layout_path))[0]).strip("_")[:70]
    stem = f"{when.strftime('%H-%M')}_Переклад_{product}"
    path = os.path.join(day, stem + ".docx")
    counter = 2
    while os.path.exists(path):
        path = os.path.join(day, f"{stem}_{counter}.docx")
        counter += 1
    return path


def _caps_runs(paragraph, text: str, size=None) -> None:
    """Слова ВЕЛИКИМИ (алергени на етикетці) — жирним."""
    from docx.shared import Pt

    parts = re.split(r"(\b[^\W\d_]{3,}(?:-[^\W\d_]+)*\b)", text)
    for part in parts:
        if not part:
            continue
        run = paragraph.add_run(part)
        letters = [c for c in part if c.isalpha()]
        if len(letters) >= 3 and all(c.isupper() for c in letters):
            run.bold = True
        if size:
            run.font.size = Pt(size)


def _segments_runs(paragraph, segments: list[Segment], size=None) -> None:
    from docx.shared import Pt

    for segment in segments:
        if not segment.text:
            continue
        if segment.allergen:
            run = paragraph.add_run(segment.text)
            run.bold = True
            if size:
                run.font.size = Pt(size)
        else:
            _caps_runs(paragraph, segment.text, size)


def _quality_text(blocks: list[TranslatedBlock]) -> str:
    quality = overall_quality(blocks)
    if quality is None:
        return "—"
    weak = sum(1 for b in blocks if b.quality is not None and b.quality < GOOD)
    return f"{round(quality * 100)}% — {quality_label(quality)}; рядків для вичитки: {weak} (позначені кольором)"


def _shade(cell, color: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), color)
    cell._tc.get_or_add_tcPr().append(shading)


def write_docx(
    label: LabelText,
    blocks: list[TranslatedBlock],
    translator: LabelTranslator,
    path: str,
    checked_by: str = "",
) -> str:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Cm(1.6))
    style = doc.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(10)

    doc.add_heading("Переклад етикетки українською", level=1)
    info = doc.add_table(rows=0, cols=2)
    info.style = "Table Grid"
    rows = [
        ("Макет", os.path.basename(label.path)),
        ("Мова оригіналу", f"{label.language_name} ({label.language})"),
        ("Текст отримано", "з текстового шару PDF (точно)" if label.source == "pdf-text" else "розпізнаванням (OCR)"),
        ("Переклад", translator.machine.description + "; терміни — за глосарієм"),
        ("Якість перекладу", _quality_text(blocks)),
        ("Дата", datetime.now().strftime("%d.%m.%Y %H:%M") + (f", {checked_by}" if checked_by else "")),
    ]
    for key, value in rows:
        cells = info.add_row().cells
        cells[0].text = key
        cells[1].text = value
        cells[0].paragraphs[0].runs[0].bold = True
        cells[0].width = Cm(5)
        cells[1].width = Cm(20)

    warn = doc.add_paragraph()
    run = warn.add_run(
        "Машинний переклад. Перед використанням його вичитує технолог. "
        "Позначки [?] і [не сходиться] — місця, де розпізнавання не впевнене або числа таблиці не "
        "сходяться арифметикою: звірте їх з макетом."
    )
    run.italic = True
    run.font.color.rgb = RGBColor(0x9A, 0x34, 0x12)
    for note in label.notes:
        doc.add_paragraph(note, style="List Bullet")

    doc.add_heading("Текст етикетки", level=2)
    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    header = table.rows[0].cells
    for cell, title in zip(header, ("Розділ", f"Оригінал ({label.language_name.lower()})", "Українською")):
        cell.text = title
        cell.paragraphs[0].runs[0].bold = True
        _shade(cell, "E8EEF4")
    order = {name: index for index, name in enumerate(_ORDER)}
    indexed = sorted(enumerate(blocks), key=lambda item: (order.get(item[1].section, 99), item[0]))
    tables: list[TranslatedBlock] = []
    for _index, block in indexed:
        if block.original_table:
            tables.append(block)
            continue
        cells = table.add_row().cells
        cells[0].text = SECTION_TITLES.get(block.section, block.section)
        _caps_runs(cells[1].paragraphs[0], block.original)
        _segments_runs(cells[2].paragraphs[0], block.translated)
        if block.quality is not None:
            mark = cells[2].add_paragraph().add_run(f"якість {round(block.quality * 100)}%")
            mark.font.size = Pt(8)
            mark.bold = True
            mark.font.color.rgb = RGBColor(0x15, 0x80, 0x3D) if block.quality >= GOOD else (
                RGBColor(0xB4, 0x53, 0x09) if block.quality >= WEAK else RGBColor(0xB9, 0x1C, 0x1C)
            )
            if block.quality < GOOD:
                _shade(cells[2], "FFF4E5" if block.quality >= WEAK else "FDE8E8")
    for row in table.rows:
        row.cells[0].width = Cm(3.2)
        row.cells[1].width = Cm(11.5)
        row.cells[2].width = Cm(11.5)

    for block in tables:
        doc.add_heading("Поживна цінність" if block.section == "nutrition" else "Таблиця", level=2)
        original = block.original_table or []
        translated = block.translated_table or []
        width = max((len(r) for r in original), default=0)
        grid = doc.add_table(rows=0, cols=width * 2)
        grid.style = "Table Grid"
        top = grid.add_row().cells
        top[0].merge(top[width - 1]).text = f"Оригінал ({label.language_name.lower()})"
        top[width].merge(top[2 * width - 1]).text = "Українською"
        for cell in (top[0], top[width]):
            cell.paragraphs[0].runs[0].bold = True
            _shade(cell, "E8EEF4")
        for source_row, target_row in zip(original, translated):
            cells = grid.add_row().cells
            for index in range(width):
                cells[index].text = source_row[index] if index < len(source_row) else ""
                cells[width + index].text = target_row[index] if index < len(target_row) else ""
            for cell in cells:
                if "[не сходиться]" in cell.text or "[?]" in cell.text:
                    _shade(cell, "FDE8E8")

    if translator.allergens:
        doc.add_heading("Алергени, виділені на етикетці", level=2)
        allergens = doc.add_table(rows=1, cols=2)
        allergens.style = "Table Grid"
        allergens.rows[0].cells[0].text = "На етикетці"
        allergens.rows[0].cells[1].text = "Українською"
        for cell in allergens.rows[0].cells:
            cell.paragraphs[0].runs[0].bold = True
            _shade(cell, "E8EEF4")
        for source, target in sorted(translator.allergens.items()):
            cells = allergens.add_row().cells
            cells[0].text = source
            cells[1].text = ""
            run = cells[1].paragraphs[0].add_run(target)
            run.bold = True
    doc.core_properties.author = checked_by or "Labels"
    doc.core_properties.title = "Переклад етикетки"
    doc.save(path)
    return path


@dataclass
class TranslationOutput:
    """Що перекладено: для показу у вікні й шлях до збереженого Word."""

    layout: str
    path: str
    language: str
    language_name: str
    source: str
    blocks: list[TranslatedBlock]
    notes: list[str]


def translate_layout(
    layout_path: str,
    language: str = "auto",
    checked_by: str = "",
    out_path: str = "",
    progress: Callable[[float, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    translator_factory: Callable[[str], LabelTranslator] | None = None,
) -> TranslationOutput:
    """Макет → текст → переклад → Word. Повертає і переклад, і шлях до .docx."""

    def step(fraction: float, message: str) -> None:
        if progress is not None:
            progress(fraction, message)

    label = extract_text(layout_path, language, progress=lambda f, m: step(f * 0.75, m), cancel=cancel)
    if not label.blocks:
        raise RuntimeError("На макеті не знайдено тексту для перекладу.")
    step(0.78, "Перекладаю")
    translator = translator_factory(label.language) if translator_factory else LabelTranslator(label.language)
    blocks, translator = translate_label(label, translator)
    step(0.95, "Зберігаю Word")
    path = out_path or output_path(layout_path)
    write_docx(label, blocks, translator, path, checked_by)
    step(1.0, "Готово")
    return TranslationOutput(layout_path, path, label.language, label.language_name, label.source, blocks, list(label.notes))


def translate_layout_to_docx(
    layout_path: str,
    language: str = "auto",
    checked_by: str = "",
    out_path: str = "",
    progress: Callable[[float, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    translator_factory: Callable[[str], LabelTranslator] | None = None,
) -> str:
    """Макет → текст → переклад → Word. Повертає шлях до .docx."""
    return translate_layout(layout_path, language, checked_by, out_path, progress, cancel, translator_factory).path
