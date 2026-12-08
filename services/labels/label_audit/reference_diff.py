"""Порівняння двох еталонів: що змінилось у рецептурі між старим і новим текстом технолога.

Старий і новий еталон можуть бути в будь-якому форматі, який читає програма (Word, PDF,
скан). Порівнюються слова по порядку; окремо — зміна жирного (виділення алергенів).
Важливі зміни позначаються: алерген, число (відсоток, маса, поживна цінність), E-код.
Звіт — Word «Зміни_еталона», його технолог може переслати чи роздрукувати.
"""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, field
from datetime import datetime

from label_audit.models import ReferenceDoc, RefToken
from label_audit.reference_check import _is_allergen

_CONTEXT = 4


@dataclass
class RefChange:
    kind: str  # added | removed | changed | bold
    before: str
    after: str
    context_before: str = ""
    context_after: str = ""
    flags: list[str] = field(default_factory=list)  # алерген | число | E-код

    @property
    def title(self) -> str:
        return {"added": "Додано", "removed": "Прибрано", "changed": "Змінено", "bold": "Виділення"}[self.kind]


def _flags(tokens: list[RefToken]) -> list[str]:
    flags: list[str] = []
    text = " ".join(token.text for token in tokens)
    if any(_is_allergen(token.text) for token in tokens):
        flags.append("алерген")
    if re.search(r"(?<![EЕ])\d", text):
        flags.append("число")
    if re.search(r"[EЕ]\s?-?\d{3}", text):
        flags.append("E-код")
    return flags


def _join(tokens: list[RefToken]) -> str:
    parts: list[str] = []
    for token in tokens:
        if parts and not token.glued:
            parts.append(" ")
        parts.append(token.text)
    return "".join(parts)


def _words(document: ReferenceDoc) -> list[RefToken]:
    """Слова еталона, розклеєні так само, як у звірці: «каротин),олія» → «каротин),» + «олія»."""
    from dataclasses import replace

    from label_audit.comparator import _explode_ref

    words: list[RefToken] = []
    for paragraph in document.paragraphs:
        words.extend(_explode_ref([replace(token) for token in paragraph.tokens]))
    return words


def compare_references(old: ReferenceDoc, new: ReferenceDoc) -> list[RefChange]:
    a, b = _words(old), _words(new)
    matcher = difflib.SequenceMatcher(None, [t.norm for t in a], [t.norm for t in b], autojunk=False)
    changes: list[RefChange] = []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            # Те саме слово, але змінилось виділення.
            for offset in range(i2 - i1):
                before, after = a[i1 + offset], b[j1 + offset]
                if old.has_bold and new.has_bold and before.bold != after.bold:
                    changes.append(
                        RefChange(
                            "bold",
                            f"{before.text} ({'жирне' if before.bold else 'звичайне'})",
                            f"{after.text} ({'жирне' if after.bold else 'звичайне'})",
                            _join(b[max(0, j1 + offset - _CONTEXT): j1 + offset]),
                            _join(b[j1 + offset + 1: j1 + offset + 1 + _CONTEXT]),
                            _flags([after]),
                        )
                    )
            continue
        kind = {"replace": "changed", "delete": "removed", "insert": "added"}[op]
        removed, added = a[i1:i2], b[j1:j2]
        context_tokens = b if added or j1 < len(b) else a
        anchor_start, anchor_end = (j1, j2) if context_tokens is b else (i1, i2)
        changes.append(
            RefChange(
                kind,
                _join(removed),
                _join(added),
                _join(context_tokens[max(0, anchor_start - _CONTEXT): anchor_start]),
                _join(context_tokens[anchor_end: anchor_end + _CONTEXT]),
                sorted(set(_flags(removed) + _flags(added)), key=["алерген", "число", "E-код"].index),
            )
        )
    return _merge_moves(changes)


def _merge_moves(changes: list[RefChange]) -> list[RefChange]:
    """Абзац, що лише переїхав (таблиця в кінці Word), — не зміна: прибрано й додано той самий текст."""
    removed = {change.before: index for index, change in enumerate(changes) if change.kind == "removed" and change.before}
    drop: set[int] = set()
    for index, change in enumerate(changes):
        if change.kind == "added" and change.after in removed and removed[change.after] not in drop:
            drop.add(index)
            drop.add(removed[change.after])
    return [change for index, change in enumerate(changes) if index not in drop]


def diff_report_path(new_path: str) -> str:
    when = datetime.now()
    day = os.path.join(os.path.dirname(os.path.abspath(new_path)), "Звірка", when.strftime("%Y-%m-%d"))
    os.makedirs(day, exist_ok=True)
    product = re.sub(r"[^\w\-]+", "_", os.path.splitext(os.path.basename(new_path))[0]).strip("_")[:60]
    stem = f"{when.strftime('%H-%M')}_Зміни_еталона_{product}"
    path = os.path.join(day, stem + ".docx")
    counter = 2
    while os.path.exists(path):
        path = os.path.join(day, f"{stem}_{counter}.docx")
        counter += 1
    return path


def write_diff_docx(old: ReferenceDoc, new: ReferenceDoc, changes: list[RefChange], path: str, checked_by: str = "") -> str:
    """Word: шапка, підсумок і таблиця «Було | Стало | Що саме»."""
    import docx
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.shared import Pt, RGBColor

    red = RGBColor(0xC0, 0x1C, 0x1C)
    green = RGBColor(0x1A, 0x7F, 0x37)
    grey = RGBColor(0x60, 0x66, 0x70)
    document = docx.Document()
    style = document.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(10)
    document.add_heading("Що змінилось в еталоні", level=1)
    meta = document.add_paragraph()
    meta.add_run("Старий: ").bold = True
    meta.add_run(os.path.basename(old.path) + "\n")
    meta.add_run("Новий: ").bold = True
    meta.add_run(os.path.basename(new.path) + "\n")
    meta.add_run("Дата: ").bold = True
    meta.add_run(datetime.now().strftime("%d.%m.%Y %H:%M"))
    if checked_by:
        meta.add_run("\nПеревірив: ").bold = True
        meta.add_run(checked_by)
    important = [change for change in changes if "алерген" in change.flags]
    numbers = [change for change in changes if "число" in change.flags]
    summary = document.add_paragraph()
    if not changes:
        summary.add_run("Тексти однакові: змін у словах і виділенні немає.").bold = True
    else:
        run = summary.add_run(f"Змін: {len(changes)}. ")
        run.bold = True
        if important:
            alert = summary.add_run(f"Зачіпають алергени: {len(important)}. ")
            alert.bold = True
            alert.font.color.rgb = red
        if numbers:
            summary.add_run(f"Зачіпають числа (відсотки, масу, поживну цінність): {len(numbers)}.")
    for note in (old.warnings + new.warnings)[:4]:
        hint = document.add_paragraph(note)
        hint.runs[0].font.color.rgb = grey
        hint.runs[0].font.size = Pt(8)
    if changes:
        table = document.add_table(rows=1, cols=4)
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for cell, title in zip(table.rows[0].cells, ("№", "Було", "Стало", "Що саме")):
            cell.paragraphs[0].add_run(title).bold = True
        for number, change in enumerate(changes, start=1):
            cells = table.add_row().cells
            cells[0].text = str(number)
            for cell, text, color, strike in (
                (cells[1], change.before, red, change.kind in {"removed", "changed"}),
                (cells[2], change.after, green, False),
            ):
                paragraph = cell.paragraphs[0]
                if change.context_before:
                    paragraph.add_run("…" + change.context_before + " ").font.color.rgb = grey
                run = paragraph.add_run(text or "—")
                run.bold = bool(text)
                if text:
                    run.font.color.rgb = color
                    run.font.strike = strike
                if change.context_after:
                    paragraph.add_run(" " + change.context_after + "…").font.color.rgb = grey
            what = cells[3].paragraphs[0]
            what.add_run(change.title).bold = True
            if change.flags:
                flag = what.add_run("\n" + ", ".join(change.flags))
                if "алерген" in change.flags:
                    flag.bold = True
                    flag.font.color.rgb = red
        for row in table.rows:
            row.cells[0].width = Pt(24)
    document.add_paragraph()
    tail = document.add_paragraph(
        "Порівняння слів по порядку. Абзац, який лише переїхав в інше місце, змінами не вважається. "
        "Якщо еталон розпізнано зі скана, перевірте позначені місця за паперовим оригіналом."
    )
    tail.runs[0].font.size = Pt(8)
    tail.runs[0].font.color.rgb = grey
    document.save(path)
    return path
