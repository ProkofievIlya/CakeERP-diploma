"""Word із тексту оригіналу: помилкові слова червоним, перелік унизу.

Вихідний файл еталона не змінюється. Технолог обирає, куди покласти новий.
"""

from __future__ import annotations

import os
from datetime import datetime

import docx
from docx.enum.text import WD_COLOR_INDEX
from docx.shared import Pt, RGBColor

from label_audit.models import Issue, ReferenceDoc
from label_audit.report_writer import KIND_TITLE, protocol_product


def _paint_error(run) -> None:
    """Велике жирне червоне слово на жовтому фоні: читається і одразу видно."""
    run.bold = True
    run.font.size = Pt(16)
    run.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    run.font.highlight_color = WD_COLOR_INDEX.YELLOW


def product_title(reference_path: str, image_path: str = "") -> str:
    """Назва виробу з імені еталона, без знаків, які Windows не пускає в ім’я файла."""
    return protocol_product(reference_path, image_path)


def _sheet_kind(partial: bool) -> str:
    return "часткова_звірка" if partial else "повна_звірка"


def sheet_filename(product: str, partial: bool, when: datetime | None = None) -> str:
    """Час і виріб, щоб друга перевірка того самого торта не затерла першу."""
    when = when or datetime.now()
    return f"{when.strftime('%H-%M')}_{product}_{_sheet_kind(partial)}.docx"


def sheet_target(report_html: str, reference_path: str, image_path: str, partial: bool) -> str:
    """Куди діалог пропонує Word: та сама папка дня, що й протокол цієї перевірки."""
    kind = _sheet_kind(partial)
    if report_html:
        folder = os.path.dirname(report_html)
        stem = os.path.splitext(os.path.basename(report_html))[0]
        if folder and stem:
            return os.path.join(folder, f"{stem}_{kind}.docx")
    when = datetime.now()
    root = os.path.dirname(os.path.abspath(reference_path or image_path or "."))
    folder = os.path.join(root, "Звірка", when.strftime("%Y-%m-%d"))
    return os.path.join(folder, sheet_filename(product_title(reference_path, image_path), partial, when))


def write_error_sheet(
    path: str,
    reference: ReferenceDoc,
    issues: list[Issue],
    product: str,
    partial: bool,
) -> None:
    """Новий Word: текст оригіналу з червоним фоном помилок і перелік унизу."""
    hot = {(key[0], key[1]) for issue in issues for key in issue.token_keys}
    document = docx.Document()
    title = document.add_heading(product, level=1)
    title.runs[0].font.size = Pt(18)
    mode = "Часткова звірка: лише позначені рядки" if partial else "Повна звірка: усі помилки"
    document.add_paragraph(f"{mode}. {datetime.now().strftime('%d.%m.%Y %H:%M')}")
    document.add_paragraph(
        "Текст оригіналу. Помилкові слова більші, жирні і червоні на жовтому фоні. Сам еталон не змінено."
    )
    if reference.paragraphs:
        for paragraph in reference.paragraphs:
            block = document.add_paragraph()
            for index, token in enumerate(paragraph.tokens):
                if index:
                    block.add_run(" ")
                run = block.add_run(token.text)
                run.bold = token.bold
                run.font.size = Pt(12)
                if (token.paragraph, token.index) in hot:
                    _paint_error(run)
    else:
        document.add_paragraph("В еталоні немає тексту.")
    document.add_heading("Перелік помилок", level=2)
    if not issues:
        document.add_paragraph("Помилок у цьому файлі немає.")
    for number, issue in enumerate(issues, start=1):
        line = document.add_paragraph()
        head = line.add_run(f"{number}. {KIND_TITLE.get(issue.kind, issue.kind)}. ")
        head.bold = True
        head.font.size = Pt(13)
        expected = " ".join(issue.expected.split()) or "—"
        actual = " ".join(issue.actual.split()) or "—"
        line.add_run("В оригіналі: ")
        _paint_error(line.add_run(expected))
        line.add_run(". На етикетці: ")
        seen = line.add_run(actual)
        seen.bold = True
        seen.font.size = Pt(14)
        line.add_run(".")
    document.save(path)
