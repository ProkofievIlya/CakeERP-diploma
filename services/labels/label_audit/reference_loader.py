"""Читання еталона: Word, текст, RTF, ODT, HTML, PDF і картинки (скан, фото).

Жирне накреслення зберігається для кожного слова. Пробіли й переноси
склеюють розірвані в редакторі шматки одного слова.
"""

from __future__ import annotations

import os
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from defusedxml import ElementTree as ET  # ODT від користувача: без XXE і «XML-бомб»

from label_audit.models import Paragraph, ReferenceDoc, RefToken
from label_audit.textnorm import meaningful_text, normalize_token


def load_reference(path: str, progress=None) -> ReferenceDoc:
    """Еталон із файлу. progress(частка, текст) — для довгого розпізнавання скану."""
    from label_audit.reference_scan import SCAN_EXTENSIONS, load_scan

    ext = os.path.splitext(path)[1].lower()
    warnings: list[str] = []
    if ext in SCAN_EXTENSIONS:
        scan = load_scan(path, progress)
        paragraphs = _paragraphs_from_words(scan.paragraphs, scan.kind)
        kind = scan.kind
        warnings.extend(scan.warnings)
        if scan.kind == "pdf-text" and not scan.bold_known:
            warnings.append("У PDF еталона немає жирного шрифту. Перевірку жирного шрифту вимкнено.")
    elif ext == ".docx":
        paragraphs = _load_docx(path)
        kind = "docx"
    elif ext in {".txt", ".text", ".csv"}:
        paragraphs = _paragraphs_from_plain(_read_text(path), bold=False)
        kind = "text"
        warnings.append("Текстовий файл не містить жирного накреслення. Перевірку жирного шрифту вимкнено.")
    elif ext == ".rtf":
        paragraphs = _load_rtf(path)
        kind = "rtf"
    elif ext == ".odt":
        paragraphs = _load_odt(path)
        kind = "odt"
    elif ext in {".html", ".htm"}:
        paragraphs = _load_html(path)
        kind = "html"
    else:
        raise ValueError(
            "Формат еталона не підтримується. Потрібен Word (.docx), текст, RTF, ODT, HTML, PDF або картинка"
            " (JPG, PNG, TIFF, BMP, WEBP)."
        )
    paragraphs = [item for item in paragraphs if item.tokens]
    for index, paragraph in enumerate(paragraphs):
        paragraph.index = index
        for token_index, token in enumerate(paragraph.tokens):
            token.paragraph = index
            token.index = token_index
    has_bold = any(token.bold for paragraph in paragraphs for token in paragraph.tokens)
    if not paragraphs:
        warnings.append("В еталоні не знайдено текст.")
    return ReferenceDoc(path=path, kind=kind, paragraphs=paragraphs, has_bold=has_bold, warnings=warnings)


_CLOSING_MARKS = set(",.;:!?)]»”…")
_OPENING_MARKS = set("([«„“")


def _tokens_from_chars(
    chars: list[tuple[str, bool]], paragraph_index: int, doubt: list[bool] | None = None
) -> list[RefToken]:
    """Склеює символи в слова. Слово жирне, якщо жирні хоча б 60% літер.

    doubt — по символу: слово розпізнано невпевнено (еталон із картинки).
    """
    if not chars:
        return []
    raw = "".join(ch for ch, _ in chars)
    raw = raw.replace("\u00a0", " ").replace("\r", "\n").replace("\x0b", "\n")
    tokens: list[RefToken] = []
    cursor = 0
    opening = ""  # «( » або «« » окремо перед словом: знак належить наступному слову
    for piece in re.split(r"\s+", raw.strip()):
        # Пробіл перед знаком у Word («соєвий ;», «целюлоза ,») — помилка набору еталона, не друку: на макеті
        # дизайнер його прибирає. Знак належить слову поруч, інакше кожне таке місце — зайва розбіжність «Знак».
        if piece and not meaningful_text(piece):
            closing = piece.strip()
            if tokens and closing and closing[0] in _CLOSING_MARKS:
                tokens[-1].text += closing
                tokens[-1].loose += closing
            elif closing and closing[-1] in _OPENING_MARKS:
                opening += closing
            continue
        # «Е1442;Е1450» у файлі часто без пробілів, на макеті — окремими кодами.
        # Крапка з комою лишається біля слова: на макеті «соєвий;» — це не зайвий знак.
        bits = [bit.strip() for bit in re.split(r"(?<=;)(?=.)", piece)]
        for bit_index, bit in enumerate(bits):
            if not bit or not meaningful_text(bit):
                continue
            start = raw.find(bit, cursor)
            if start < 0:
                start = cursor
            end = min(len(chars), start + len(bit))
            cursor = max(cursor, end)
            bold_letters = 0
            letters = 0
            for ch, is_bold in chars[start:end]:
                if ch.isalpha():
                    letters += 1
                    if is_bold:
                        bold_letters += 1
            if letters == 0:
                bold = any(is_bold for _, is_bold in chars[start:end])
            else:
                bold = bold_letters / letters >= 0.6
            norm = normalize_token(bit)
            if not norm:
                continue
            tokens.append(
                RefToken(
                    text=(opening + bit) if bit_index == 0 else bit,
                    norm=norm,
                    bold=bold,
                    paragraph=paragraph_index,
                    index=len(tokens),
                    glued=bit_index > 0,
                    doubtful=bool(doubt) and any(doubt[start:end]),
                    loose=opening if bit_index == 0 else "",
                )
            )
            opening = ""
    return tokens


def _paragraphs_from_words(items: list[list[tuple]], source: str) -> list[Paragraph]:
    """Абзаци з розпізнаних слів (текст, жирне[, сумнівне])."""
    paragraphs: list[Paragraph] = []
    for words in items:
        chars: list[tuple[str, bool]] = []
        doubt: list[bool] = []
        for word in words:
            text, bold = word[0], bool(word[1])
            doubtful = bool(word[2]) if len(word) > 2 else False
            if chars:
                chars.append((" ", False))
                doubt.append(False)
            chars.extend((ch, bold) for ch in text)
            doubt.extend(doubtful for _ in text)
        tokens = _tokens_from_chars(chars, len(paragraphs), doubt)
        if tokens:
            paragraphs.append(Paragraph(index=len(paragraphs), tokens=tokens, source=source))
    return paragraphs


def _paragraphs_from_plain(text: str, bold: bool) -> list[Paragraph]:
    paragraphs: list[Paragraph] = []
    for block in re.split(r"\n\s*\n", text):
        line = " ".join(part.strip() for part in block.splitlines())
        chars = [(ch, bold) for ch in line]
        tokens = _tokens_from_chars(chars, len(paragraphs))
        if tokens:
            paragraphs.append(Paragraph(index=len(paragraphs), tokens=tokens, source="text"))
    return paragraphs


def _read_text(path: str) -> str:
    data = Path(path).read_bytes()
    best = ""
    best_score = -1
    for encoding in ("utf-8-sig", "utf-8", "cp1251", "cp866"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        score = len(re.findall(r"[А-Яа-яІіЇїЄєҐґ]", text))
        if score > best_score:
            best = text
            best_score = score
    if not best and data:
        best = data.decode("utf-8", errors="replace")
    return best


def _run_is_bold(run) -> bool:
    if run.bold is True:
        return True
    if run.bold is False:
        return False
    style = getattr(run, "style", None)
    font = getattr(style, "font", None) if style is not None else None
    if font is not None and font.bold:
        return True
    parent = getattr(run, "_parent", None)
    pstyle = getattr(parent, "style", None) if parent is not None else None
    pfont = getattr(pstyle, "font", None) if pstyle is not None else None
    return bool(pfont is not None and pfont.bold)


def _run_is_caps(run) -> bool:
    """Слово набрано малими, але у Word оформлено ВЕЛИКИМИ ЛІТЕРАМИ чи капітеллю."""
    for owner in (run, getattr(run, "style", None), _paragraph_style_owner(run)):
        font = getattr(owner, "font", None) if owner is not None else None
        if font is None:
            continue
        for flag in (font.all_caps, font.small_caps):
            if flag is True:
                return True
            if flag is False:
                return False
    return False


def _paragraph_style_owner(run):
    parent = getattr(run, "_parent", None)
    return getattr(parent, "style", None) if parent is not None else None


def _chars_from_paragraph(paragraph) -> list[tuple[str, bool]]:
    chars: list[tuple[str, bool]] = []
    for run in paragraph.runs:
        bold = _run_is_bold(run)
        text = run.text or ""
        text = text.replace("\u00a0", " ")
        if text and _run_is_caps(run):
            text = text.upper()
        for ch in text:
            chars.append((ch, bold))
    return chars


def _load_docx(path: str) -> list[Paragraph]:
    import docx

    document = docx.Document(path)
    paragraphs: list[Paragraph] = []

    def add(paragraph, source: str) -> None:
        tokens = _tokens_from_chars(_chars_from_paragraph(paragraph), len(paragraphs))
        if tokens:
            paragraphs.append(Paragraph(index=len(paragraphs), tokens=tokens, source=source))

    for paragraph in document.paragraphs:
        add(paragraph, "body")

    # Об’єднана клітинка повторюється в кожному рядку — читаємо її один раз.
    # Тримаємо самі елементи, а не id(): id звільненого lxml-проксі використовується знову,
    # і тоді випадкові клітинки (числа поживної цінності) зникали з еталона.
    seen_cells: list = []
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                element = cell._tc
                if any(element is other for other in seen_cells):
                    continue
                seen_cells.append(element)
                for paragraph in cell.paragraphs:
                    add(paragraph, "table")

    for section in document.sections:
        for container, source in (
            (section.header, "header"),
            (section.footer, "footer"),
        ):
            try:
                for paragraph in container.paragraphs:
                    add(paragraph, source)
            except Exception:
                continue
    return paragraphs


def _load_rtf(path: str) -> list[Paragraph]:
    data = Path(path).read_bytes()
    # Word зазвичай пише RTF у Windows-1251, якщо немає \ansicpg.
    encoding = "cp1251"
    head = data[:400].decode("latin1", errors="ignore")
    match = re.search(r"\\ansicpg(\d+)", head)
    if match:
        code = match.group(1)
        encoding = {"1251": "cp1251", "65001": "utf-8", "1252": "cp1252"}.get(code, "cp1251")
    text = data.decode(encoding, errors="replace")
    paragraphs: list[Paragraph] = []
    chars: list[tuple[str, bool]] = []
    bold = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            if text.startswith("\\b0", i):
                bold = False
                i += 3
                continue
            if text.startswith("\\b", i) and (i + 2 >= len(text) or not text[i + 2].isalpha()):
                bold = True
                i += 2
                continue
            if text.startswith("\\par", i) or text.startswith("\\line", i):
                tokens = _tokens_from_chars(chars, len(paragraphs))
                if tokens:
                    paragraphs.append(Paragraph(index=len(paragraphs), tokens=tokens, source="rtf"))
                chars = []
                i += 4 if text.startswith("\\par", i) else 5
                continue
            if text.startswith("\\u", i):
                m = re.match(r"\\u(-?\d+)\??", text[i:])
                if m:
                    code = int(m.group(1))
                    if code < 0:
                        code += 65536
                    chars.append((chr(code), bold))
                    i += len(m.group(0))
                    continue
            if text.startswith("\\'", i):
                hexpart = text[i + 2 : i + 4]
                try:
                    chars.append((bytes.fromhex(hexpart).decode(encoding), bold))
                except ValueError:
                    pass
                i += 4
                continue
            # Пропустити керівне слово.
            m = re.match(r"\\[a-zA-Z]+-?\d* ?", text[i:])
            if m:
                i += len(m.group(0))
                continue
            i += 1
            continue
        if ch in "{}":
            i += 1
            continue
        if ch == "\n":
            i += 1
            continue
        chars.append((ch, bold))
        i += 1
    tokens = _tokens_from_chars(chars, len(paragraphs))
    if tokens:
        paragraphs.append(Paragraph(index=len(paragraphs), tokens=tokens, source="rtf"))
    return paragraphs


def _load_odt(path: str) -> list[Paragraph]:
    with zipfile.ZipFile(path) as archive:
        content = archive.read("content.xml")
    root = ET.fromstring(content)
    bold_styles = set()
    for style in root.iter("{urn:oasis:names:tc:opendocument:xmlns:style:1.0}style"):
        name = style.attrib.get("{urn:oasis:names:tc:opendocument:xmlns:style:1.0}name")
        for prop in style.iter("{urn:oasis:names:tc:opendocument:xmlns:style:1.0}text-properties"):
            weight = prop.attrib.get("{urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0}font-weight", "")
            if weight.lower() == "bold" and name:
                bold_styles.add(name)
    paragraphs: list[Paragraph] = []
    for paragraph in root.iter("{urn:oasis:names:tc:opendocument:xmlns:text:1.0}p"):
        chars: list[tuple[str, bool]] = []

        def walk(node, bold: bool, chars: list[tuple[str, bool]] = chars) -> None:
            style_name = node.attrib.get("{urn:oasis:names:tc:opendocument:xmlns:text:1.0}style-name")
            this_bold = bold or (style_name in bold_styles)
            if node.text:
                chars.extend((ch, this_bold) for ch in node.text)
            for child in list(node):
                walk(child, this_bold)
                if child.tail:
                    chars.extend((ch, this_bold) for ch in child.tail)

        walk(paragraph, False)
        tokens = _tokens_from_chars(chars, len(paragraphs))
        if tokens:
            paragraphs.append(Paragraph(index=len(paragraphs), tokens=tokens, source="odt"))
    return paragraphs


class _HtmlCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[list[tuple[str, bool]]] = []
        self._chars: list[tuple[str, bool]] = []
        self._bold = 0
        self._skip = 0

    def handle_starttag(self, tag, attrs) -> None:
        tag = tag.lower()
        if tag in {"script", "style"}:
            self._skip += 1
        if tag in {"b", "strong", "h1", "h2", "h3", "h4"}:
            self._bold += 1
        if tag in {"p", "div", "tr", "li", "h1", "h2", "h3", "br"}:
            self._flush()

    def handle_endtag(self, tag) -> None:
        tag = tag.lower()
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1
        if tag in {"b", "strong", "h1", "h2", "h3", "h4"} and self._bold:
            self._bold -= 1
        if tag in {"p", "div", "tr", "li"}:
            self._flush()

    def handle_data(self, data) -> None:
        if self._skip or not data:
            return
        self._chars.extend((ch, self._bold > 0) for ch in data)

    def _flush(self) -> None:
        if any(not ch.isspace() for ch, _ in self._chars):
            self.paragraphs.append(self._chars)
        self._chars = []

    def close(self) -> None:
        self._flush()
        super().close()


def _load_html(path: str) -> list[Paragraph]:
    parser = _HtmlCollector()
    parser.feed(_read_text(path))
    parser.close()
    paragraphs: list[Paragraph] = []
    for chars in parser.paragraphs:
        tokens = _tokens_from_chars(chars, len(paragraphs))
        if tokens:
            paragraphs.append(Paragraph(index=len(paragraphs), tokens=tokens, source="html"))
    return paragraphs
