"""Еталон із PDF або картинки (скан, фото, скриншот тексту технолога).

PDF із живим текстом (експорт із Word) читається буква в букву разом із жирністю шрифту.
Скан, фото чи PDF без тексту розпізнається Tesseract (укр + рос + англ) по сторінках:
сторінка повертається прямо, вирівнюється нахил, рядки збираються в абзаци за відступами.

Жирне в картинці визначається за товщиною штриха відносно висоти букви. Слово
вважається жирним лише тоді, коли штрих явно товщий за звичайний текст цієї сторінки:
хибний «жирний» в еталоні дав би хибну тривогу на макеті, пропуск — ні.

Результат розпізнавання кешується за відбитком файла: вікно і звірка не читають той самий
скан двічі.
"""

from __future__ import annotations

import json
import logging
import os
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from label_audit.textnorm import meaningful_text

log = logging.getLogger("label_audit")

SCAN_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
SCAN_PDF_EXTENSIONS = {".pdf"}
SCAN_EXTENSIONS = SCAN_IMAGE_EXTENSIONS | SCAN_PDF_EXTENSIONS

# Підняти, коли зміниться саме читання еталона. Інакше кеш віддасть старий текст.
SCAN_CACHE_VERSION = 4

# Скільки букв на сторінці PDF вистачає, щоб вірити текстовому шару без розпізнавання.
_LAYER_LETTERS = 40
# Слово жирне, якщо штрих товщий, ніж у звичайних слів тієї ж висоти, щонайменше в стільки разів.
_BOLD_RATIO = 1.33
_BOLD_RATIO_SHORT = 1.45
# Якщо «жирних» більше цієї частки, поріг не розділяє накреслення — жирне не ставимо.
_BOLD_MAX_SHARE = 0.55
_MIN_CONF = 30.0
_DOUBT_CONF = 65.0
# Нижче цієї впевненості розбіжність на слові еталона — «подивитись», а не «брак».
_SOFT_CONF = 85.0

Progress = Callable[[float, str], None]

# Абзац: список слів (текст, жирне, прочитано невпевнено).
ScanParagraph = list[tuple[str, bool, bool]]


@dataclass
class ScanResult:
    kind: str  # "pdf-text", "pdf-scan", "image"
    paragraphs: list[ScanParagraph] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bold_known: bool = False


def is_scan_reference(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in SCAN_EXTENSIONS


def load_scan(path: str, progress: Progress | None = None, use_cache: bool = True) -> ScanResult:
    """Абзаци еталона з PDF або картинки."""
    digest = ""
    if use_cache:
        try:
            from label_audit.pdf_layers import file_digest

            digest = file_digest(path, 24)
        except OSError:
            digest = ""
        cached = _cache_load(digest) if digest else None
        if cached is not None:
            return cached
    ext = os.path.splitext(path)[1].lower()
    if ext in SCAN_PDF_EXTENSIONS:
        result = _load_pdf(path, progress)
    elif ext in SCAN_IMAGE_EXTENSIONS:
        result = _load_image(path, progress)
    else:
        raise ValueError("Це не PDF і не зображення.")
    if digest and result.paragraphs:
        _cache_save(digest, result)
    return result


# ------------------------------------------------------------------ PDF


def _load_pdf(path: str, progress: Progress | None) -> ScanResult:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    from label_audit.pdf_source import PdfPage, _page_words

    _step(progress, 0.03, "Читаю текст PDF")
    document = pdfium.PdfDocument(path)
    pages_text: list[list | None] = []
    try:
        for index in range(len(document)):
            page = document[index]
            width_pt, height_pt = page.get_size()
            textpage = page.get_textpage()
            try:
                info = PdfPage(np.zeros((1, 1, 3), np.uint8), 1.0, width_pt, height_pt, 0)
                words = _page_words(raw, textpage, info, 0, index, 0)
            finally:
                textpage.close()
                page.close()
            letters = sum(1 for word in words for ch in word.text if ch.isalpha())
            pages_text.append(words if letters >= _LAYER_LETTERS else None)
    finally:
        document.close()
    if not pages_text:
        raise ValueError("У PDF немає сторінок.")

    result = ScanResult("pdf-text")
    scanned_pages = [index for index, words in enumerate(pages_text) if words is None]
    images: list[np.ndarray] = []
    if scanned_pages:
        from label_audit.pdf_source import render_pages

        _step(progress, 0.08, "Рендер сторінок PDF без тексту")
        rendered = render_pages(path)
        images = [page.image for page in rendered]
    bold_seen = False
    for index, words in enumerate(pages_text):
        if words is not None:
            lines = _group_layer_lines(words)
            result.paragraphs.extend(_paragraphs_from_lines(lines))
            bold_seen = bold_seen or any(word.font_bold for word in words)
            continue
        if index >= len(images):
            continue
        fraction = 0.1 + 0.85 * scanned_pages.index(index) / max(1, len(scanned_pages))
        _step(progress, fraction, f"Розпізнаю сторінку {index + 1} із {len(pages_text)}")
        page = _read_page(_shrink_render(images[index]))
        result.paragraphs.extend(page.paragraphs)
        result.warnings.extend(page.warnings)
        bold_seen = bold_seen or page.bold_known
    if scanned_pages:
        # Хоч одна сторінка розпізнана — еталон може містити помилку OCR.
        result.kind = "pdf-scan"
        result.warnings.insert(
            0,
            "Еталон — PDF без тексту (скан). Текст розпізнано автоматично: перевірте розпізнаний еталон "
            "праворуч, перш ніж довіряти звірці.",
        )
    result.bold_known = bold_seen
    result.warnings = _unique(result.warnings)
    _step(progress, 1.0, "Еталон прочитано")
    return result


@dataclass
class _Line:
    words: list[tuple[str, bool, bool]]
    top: float
    bottom: float
    left: float
    right: float
    page: int = 0
    block: str = ""

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)


def _group_layer_lines(words) -> list[_Line]:
    lines: list[_Line] = []
    current_id = None
    for word in words:
        x, y, w, h = word.bbox
        bold = bool(word.font_bold)
        if lines and word.line_id == current_id:
            line = lines[-1]
            line.words.append((word.text, bold, False))
            line.top = min(line.top, y)
            line.bottom = max(line.bottom, y + h)
            line.left = min(line.left, x)
            line.right = max(line.right, x + w)
            continue
        current_id = word.line_id
        page = int(re.match(r"pdf(\d+)", word.line_id).group(1)) if word.line_id.startswith("pdf") else 0
        lines.append(_Line([(word.text, bold, False)], y, y + h, x, x + w, page))
    return lines


def _paragraphs_from_lines(lines: list[_Line]) -> list[ScanParagraph]:
    """Рядки → абзаци. Новий абзац: інший блок, велика щілина між рядками або короткий попередній рядок."""
    if not lines:
        return []
    heights = sorted(line.height for line in lines)
    median_h = heights[len(heights) // 2]
    right_edge = max(line.right for line in lines)
    left_edge = min(line.left for line in lines)
    width = max(1.0, right_edge - left_edge)
    paragraphs: list[ScanParagraph] = []
    current: ScanParagraph = []
    previous: _Line | None = None
    for line in lines:
        new_paragraph = previous is None
        if previous is not None:
            gap = line.top - previous.bottom
            if line.page != previous.page or line.block != previous.block:
                new_paragraph = True
            elif gap > max(previous.height, line.height, median_h) * 0.75:
                new_paragraph = True
            elif gap < -median_h * 0.5:
                # Рядок вище попереднього: інша колонка або клітинка таблиці.
                new_paragraph = True
            elif previous.right < right_edge - width * 0.25 and not previous.words[-1][0].endswith("-"):
                new_paragraph = True
        if new_paragraph and current:
            paragraphs.append(current)
            current = []
        words = list(line.words)
        if current and words and current[-1][0].endswith("-") and words[0][0][:1].islower():
            # Перенос «борош-\nно» в межах абзацу.
            text, bold, doubtful = current.pop()
            first, first_bold, first_doubtful = words.pop(0)
            current.append((text[:-1] + first, bold and first_bold, doubtful or first_doubtful))
        current.extend(words)
        previous = line
    if current:
        paragraphs.append(current)
    return [paragraph for paragraph in paragraphs if any(meaningful_text(word[0]) for word in paragraph)]


def _shrink_render(image: np.ndarray, long_side: int = 4200) -> np.ndarray:
    """Рендер PDF буває 700+ dpi. Для сторінки тексту досить ~360 dpi A4."""
    height, width = image.shape[:2]
    if max(height, width) <= long_side:
        return image
    factor = long_side / max(height, width)
    return cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)


# ------------------------------------------------------------------ картинка


def _load_image(path: str, progress: Progress | None) -> ScanResult:
    from label_audit.ocr_engine import load_bgr

    _step(progress, 0.03, "Відкриваю картинку еталона")
    pages = load_bgr(path)
    result = ScanResult("image")
    result.warnings.append(
        "Еталон — картинка. Текст розпізнано автоматично: перевірте розпізнаний еталон праворуч, "
        "перш ніж довіряти звірці."
    )
    for index, image in enumerate(pages):
        _step(progress, 0.08 + 0.88 * index / max(1, len(pages)), f"Розпізнаю сторінку {index + 1} із {len(pages)}")
        page = _read_page(image)
        result.paragraphs.extend(page.paragraphs)
        result.warnings.extend(page.warnings)
        result.bold_known = result.bold_known or page.bold_known
    result.warnings = _unique(result.warnings)
    _step(progress, 1.0, "Еталон прочитано")
    return result


def flatten_sheet(image: np.ndarray) -> tuple[np.ndarray, bool]:
    """Фото аркуша на столі: знаходить світлий чотирикутник аркуша і випрямляє перспективу.

    Повертає зображення і чи було випрямлення. Скан (аркуш на весь кадр), картинка без
    чіткого аркуша чи дивна форма — без змін: краще прочитати як є, ніж обрізати текст.
    """
    height, width = image.shape[:2]
    if min(height, width) < 300:
        return image, False
    scale = 900.0 / max(height, width)
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image.copy()
    scale = min(scale, 1.0)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    _, paper = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # Текст на аркуші — дірки в масці; закриваємо, щоб аркуш став суцільним.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    paper = cv2.morphologyEx(paper, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(paper, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return image, False
    sheet = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(sheet)
    frame = small.shape[0] * small.shape[1]
    if area < frame * 0.2:
        return image, False
    quad = None
    perimeter = cv2.arcLength(sheet, True)
    for epsilon in (0.02, 0.03, 0.04, 0.05):
        approx = cv2.approxPolyDP(sheet, epsilon * perimeter, True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            quad = approx.reshape(4, 2).astype(np.float32)
            break
    if quad is None:
        return image, False
    # Аркуш уже займає майже весь кадр і стоїть рівно — це скан, не чіпаємо.
    x, y, w, h = cv2.boundingRect(quad.astype(np.int32))
    margin = min(x, y, small.shape[1] - (x + w), small.shape[0] - (y + h))
    if area > frame * 0.9 and margin < 0.02 * max(small.shape[:2]):
        return image, False
    quad /= scale
    ordered = _order_corners(quad)
    top = np.linalg.norm(ordered[1] - ordered[0])
    bottom = np.linalg.norm(ordered[2] - ordered[3])
    left = np.linalg.norm(ordered[3] - ordered[0])
    right = np.linalg.norm(ordered[2] - ordered[1])
    out_w, out_h = int(max(top, bottom)), int(max(left, right))
    if out_w < 200 or out_h < 200:
        return image, False
    target = np.float32([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]])
    matrix = cv2.getPerspectiveTransform(ordered, target)
    flat = cv2.warpPerspective(image, matrix, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    # Край аркуша (тінь, обріз) — геть, щоб не читався як «текст».
    trim = int(min(out_w, out_h) * 0.008)
    if trim:
        flat = flat[trim:-trim, trim:-trim]
    return flat, True


def _order_corners(points: np.ndarray) -> np.ndarray:
    """Кути за годинниковою, починаючи з лівого верхнього."""
    total = points.sum(axis=1)
    diff = np.diff(points, axis=1).ravel()
    return np.float32(
        [points[np.argmin(total)], points[np.argmin(diff)], points[np.argmax(total)], points[np.argmax(diff)]]
    )


def _page_reads_better_turned(image: np.ndarray) -> bool:
    """Чи читається сторінка краще, перевернута на 180°. Порівнює слова кирилицею в смузі тексту."""
    from label_audit.ocr_engine import _tesseract_tsv, find_tesseract, tessdata_dir
    from label_audit.orient import rotate_image

    try:
        tess, data_dir = find_tesseract(), tessdata_dir()
    except Exception:
        return False
    height, width = image.shape[:2]
    factor = min(1.0, 1800.0 / max(width, 1))
    view = cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA) if factor < 1 else image
    h = view.shape[0]
    strip = view[int(h * 0.3): int(h * 0.55)]
    language = "ukr" if os.path.isfile(os.path.join(data_dir, "ukr.traineddata")) else _languages(data_dir)

    def score(picture: np.ndarray) -> float:
        rows = _tesseract_tsv(picture, language, tess, data_dir, 6)
        return float(sum(1 for row in rows if row["conf"] >= 60 and re.search(r"[а-яіїєґ]{3,}", row["text"].lower())))

    upright = score(strip)
    if upright >= 12:
        return False
    turned = score(rotate_image(strip, 2))
    log.info("Сторінка еталона: слів 0° → %.0f, 180° → %.0f", upright, turned)
    return turned >= 4 and turned > upright * 1.5


def _languages(data_dir: str) -> str:
    codes = [code for code in ("ukr", "rus", "eng") if os.path.isfile(os.path.join(data_dir, f"{code}.traineddata"))]
    return "+".join(codes) or "eng"


# Слово зі змішаного прочитання (укр+рос+англ) замість українського, якщо воно впевненіше
# щонайменше на стільки. Українська модель читає «і», «ї», «є» без втрат, змішана — «%», «kJ»,
# «kcal», «E300», «0,1»; так кожне слово береться з того прочитання, яке його краще бачить.
_MIXED_MARGIN = 5.0


def _iou(first: tuple[int, int, int, int], second: tuple[int, int, int, int]) -> float:
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    width = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    height = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = width * height
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def merge_readings(ukrainian: list[dict], mixed: list[dict]) -> list[dict]:
    """Українське прочитання, де слова з цифрами й латиницею взято зі змішаного."""
    if not mixed:
        return ukrainian
    if not ukrainian:
        return mixed
    merged: list[dict] = []
    for row in ukrainian:
        best = None
        best_iou = 0.5
        for other in mixed:
            # Сусідні рядки не перетинаються: грубий відсів, щоб не рахувати IoU з усією сторінкою.
            if abs(other["box"][1] - row["box"][1]) > max(row["box"][3], other["box"][3]):
                continue
            overlap = _iou(row["box"], other["box"])
            if overlap > best_iou:
                best, best_iou = other, overlap
        if best is not None and best["text"] != row["text"] and best["conf"] >= row["conf"] + _MIXED_MARGIN:
            merged.append({**row, "text": best["text"], "conf": best["conf"]})
        elif best is not None and best["text"] != row["text"] and _has_digit(row["text"] + best["text"]):
            # Прочтення не зійшлися на числі: слово сумнівне, розбіжність на ньому — «подивитись».
            merged.append({**row, "conf": min(row["conf"], _SOFT_CONF - 1)})
        else:
            merged.append(row)
    return merged


# Типові підміни Tesseract в українських словах: що прочитано → як має бути.
_OCR_CONFUSIONS = (
    ("бе", "є"), ("е", "є"), ("є", "е"), ("і", "ї"), ("ї", "і"), ("i", "і"), ("ь", "ъ"),
    ("и", "й"), ("й", "и"), ("г", "ґ"), ("ш", "щ"), ("ц", "щ"), ("н", "и"), ("п", "н"), ("rn", "т"),
)


def correct_by_lexicon(word: str) -> str | None:
    """Слово, якого немає в словнику, але одна типова підміна дає часте слово: «СОБЕВИЙ» → «СОЄВИЙ».

    Регістр зберігається. None — виправляти нічого.
    """
    from label_audit.reference_check import lexicon

    core = re.match(r"^([«(\[\"']*)(.*?)([»)\]\"'.,;:!?]*)$", word)
    if core is None:
        return None
    head, body, tail = core.groups()
    low = body.casefold()
    if len(low) < 4 or not re.fullmatch(r"[а-яіїєґ'a-z]+", low):
        return None
    words = lexicon()
    if words.get(low, 0) >= 2:
        return None
    best, best_count = None, 0
    for wrong, right in _OCR_CONFUSIONS:
        start = low.find(wrong)
        while start >= 0:
            candidate = low[:start] + right + low[start + len(wrong):]
            count = words.get(candidate, 0)
            if count > best_count:
                best, best_count = candidate, count
            start = low.find(wrong, start + 1)
    if best is None or best_count < 3:
        return None
    if body.isupper():
        fixed = best.upper()
    elif body[:1].isupper():
        fixed = best[:1].upper() + best[1:]
    else:
        fixed = best
    return head + fixed + tail


def _has_digit(text: str) -> bool:
    return any(ch.isdigit() for ch in text)


# «75%» українська модель читає «7555», «28,5795», «4,595»: знак % як 55/95/90/96.
_PERCENT_LIKE = re.compile(r"\d(?:55|95|90|96|9о|90|70)[),.;:]*$")


def _fix_by_lexicon(rows: list[dict]) -> list[dict]:
    """Слова з типовою підміною букв виправляються за словником і стають сумнівними («подивитись»)."""
    fixed: list[dict] = []
    for row in rows:
        better = correct_by_lexicon(row["text"])
        if better and better != row["text"]:
            fixed.append({**row, "text": better, "conf": min(row["conf"], _SOFT_CONF - 1)})
        else:
            fixed.append(row)
    return fixed


def _fix_percent_slips(image: np.ndarray, rows: list[dict], languages: str, tess: str, data_dir: str) -> list[dict]:
    """Число, схоже на «%» прочитаний цифрами, перечитується рядком змішаною моделлю.

    На всю сторінку змішана модель теж може помилитись, а вузька смужка рядка з цим
    числом читається впевнено: «перевищує 75% - 6 місяців».
    """
    from label_audit.ocr_engine import _tesseract_tsv

    height, width = image.shape[:2]
    fixed: list[dict] = []
    budget = 40
    for row in rows:
        text = row["text"]
        if budget <= 0 or "%" in text or not _PERCENT_LIKE.search(text):
            fixed.append(row)
            continue
        budget -= 1
        x, y, w, h = row["box"]
        pad_x, pad_y = int(h * 4), max(4, int(h * 0.5))
        x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
        x1, y1 = min(width, x + w + pad_x), min(height, y + h + pad_y)
        strip = image[y0:y1, x0:x1]
        candidate = None
        digits = re.sub(r"\D", "", text)[:2]
        for other in _tesseract_tsv(strip, languages, tess, data_dir, 7):
            if "%" in other["text"] and re.sub(r"\D", "", other["text"]).startswith(digits) and other["conf"] >= 60:
                candidate = other
                break
        if candidate is not None:
            fixed.append({**row, "text": candidate["text"], "conf": min(row["conf"], candidate["conf"])})
        else:
            fixed.append(row)
    return fixed


def _read_page(image: np.ndarray) -> ScanResult:
    from label_audit.ocr_engine import _deskew, _prepare_for_reading, _tesseract_tsv, find_tesseract, tessdata_dir
    from label_audit.orient import rotate_image, upright_turns

    result = ScanResult("image")
    if image is None or image.size == 0:
        return result
    image, flattened = flatten_sheet(image)
    if flattened:
        result.warnings.append("На фото знайдено аркуш: перспективу випрямлено, фон довкола обрізано.")
    try:
        turns = upright_turns(image)
    except Exception as exc:  # положення не визначено — читаємо як є
        log.warning("Поворот сторінки еталона не визначено: %s", exc)
        turns = 0
    if turns:
        image = rotate_image(image, turns)
    # Поворот налаштовано на етикетки; аркуш тексту перевіряємо читанням: 0° чи 180°.
    if _page_reads_better_turned(image):
        image = rotate_image(image, 2)
    # Фото з телефона буває 8000 px: для аркуша тексту досить ~5000, інакше Tesseract довго думає.
    image = _shrink_render(image, 5000)
    sharp, _gray, _scale = _prepare_for_reading(image, target_width=2600, max_scale=3.0)
    straight, _undo = _deskew(sharp)
    tess = find_tesseract()
    data_dir = tessdata_dir()
    languages = _languages(data_dir)
    if languages.startswith("ukr+"):
        rows = merge_readings(
            _tesseract_tsv(straight, "ukr", tess, data_dir, 3),
            _tesseract_tsv(straight, languages, tess, data_dir, 3),
        )
        rows = _fix_percent_slips(straight, rows, languages, tess, data_dir)
    else:
        rows = _tesseract_tsv(straight, languages, tess, data_dir, 3)
    rows = _fix_by_lexicon(rows)
    if not rows:
        result.warnings.append("На сторінці еталона не знайдено тексту.")
        return result
    gray = cv2.cvtColor(straight, cv2.COLOR_BGR2GRAY) if straight.ndim == 3 else straight
    words = [row for row in rows if row["conf"] >= _MIN_CONF and meaningful_text(row["text"])]
    doubtful = [row for row in words if row["conf"] < _DOUBT_CONF and sum(ch.isalpha() for ch in row["text"]) >= 3]
    bold_flags, bold_known = _bold_flags(gray, words)
    lines: list[_Line] = []
    index_of: dict[str, int] = {}
    for row, bold in zip(words, bold_flags):
        x, y, w, h = row["box"]
        key = row["line"]
        unsure = row["conf"] < _SOFT_CONF
        if key in index_of:
            line = lines[index_of[key]]
            line.words.append((row["text"], bold, unsure))
            line.top = min(line.top, y)
            line.bottom = max(line.bottom, y + h)
            line.left = min(line.left, x)
            line.right = max(line.right, x + w)
        else:
            index_of[key] = len(lines)
            lines.append(_Line([(row["text"], bold, unsure)], y, y + h, x, x + w))
    result.paragraphs = _paragraphs_from_lines(lines)
    result.bold_known = bold_known
    if words and len(doubtful) > max(3, len(words) * 0.08):
        result.warnings.append(
            f"Еталон розпізнано з сумнівами ({len(doubtful)} із {len(words)} слів). Краще скан від 300 dpi "
            "або PDF, збережений із Word."
        )
    if not bold_known:
        result.warnings.append("У картинці еталона жирне не розрізнено. Перевірку жирного шрифту вимкнено.")
    return result


def _stroke_value(gray: np.ndarray, row: dict) -> float | None:
    """Товщина штриха слова в пікселях. Короткі слова й розділові знаки не міряються."""
    from label_audit.boldness import measure_stroke

    if sum(ch.isalpha() for ch in row["text"]) < 3:
        return None
    value = measure_stroke(gray, row["box"])
    return value if value is not None and value > 0 else None


def _bold_flags(gray: np.ndarray, rows: list[dict]) -> tuple[list[bool], bool]:
    """Жирне за товщиною штриха. Друге значення — чи вдалося розрізнити накреслення.

    Еталон — це зазвичай аркуш із Word одним шрифтом: товщина штриха звичайного тексту
    однакова, у жирного — в 1,4–1,6 раза більша. Більший кегль має товщий штрих і без
    жирності, тому слово порівнюється зі словами схожої висоти.
    """
    values = [_stroke_value(gray, row) for row in rows]
    heights = [float(row["box"][3]) for row in rows]
    measured = [(value, height) for value, height in zip(values, heights) if value is not None]
    if len(measured) < 12:
        return [False] * len(rows), False
    page_stroke = statistics.median(value for value, _ in measured)
    page_height = statistics.median(height for _, height in measured)
    flags: list[bool] = []
    for value, height in zip(values, heights):
        if value is None:
            flags.append(False)
            continue
        similar = [other for other, other_h in measured if height * 0.8 <= other_h <= height * 1.25]
        if len(similar) >= 8:
            regular = statistics.median(similar)
        else:
            regular = page_stroke * max(1.0, height / max(page_height, 1.0))
        flags.append(value >= regular * _BOLD_RATIO)
    for index, (value, row) in enumerate(zip(values, rows)):
        # Три букви («ТОВ», «ГМО») міряються гірше: потрібен явніший штрих.
        if flags[index] and value is not None and sum(ch.isalpha() for ch in row["text"]) == 3:
            similar = [other for other, other_h in measured if heights[index] * 0.8 <= other_h <= heights[index] * 1.25]
            regular = statistics.median(similar) if len(similar) >= 8 else page_stroke
            flags[index] = value >= regular * _BOLD_RATIO_SHORT
    share = sum(flags) / len(measured)
    if share > _BOLD_MAX_SHARE or not any(flags):
        return [False] * len(rows), False
    # Короткі слова («до», «та», «і») не міряються: між двома жирними в одному рядку — жирні.
    for index in range(1, len(rows) - 1):
        if values[index] is not None or flags[index]:
            continue
        before, after = rows[index - 1], rows[index + 1]
        if before["line"] == rows[index]["line"] == after["line"] and flags[index - 1] and flags[index + 1]:
            flags[index] = True
    return flags, True


# ------------------------------------------------------------------ кеш


def _cache_path(digest: str) -> Path:
    from label_audit.prefs import app_home

    return app_home() / "reference-cache" / f"v{SCAN_CACHE_VERSION}-{digest}.json"


def _cache_load(digest: str) -> ScanResult | None:
    path = _cache_path(digest)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        paragraphs = [
            [(str(word[0]), bool(word[1]), bool(word[2]) if len(word) > 2 else False) for word in paragraph]
            for paragraph in data["paragraphs"]
        ]
        return ScanResult(
            str(data.get("kind", "image")),
            paragraphs,
            [str(item) for item in data.get("warnings", [])],
            bool(data.get("bold_known", False)),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _cache_save(digest: str, result: ScanResult) -> None:
    path = _cache_path(digest)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "kind": result.kind,
            "paragraphs": result.paragraphs,
            "warnings": result.warnings,
            "bold_known": result.bold_known,
        }
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except OSError as exc:
        log.warning("Кеш еталона не збережено: %s", exc)


def _step(progress: Progress | None, fraction: float, message: str) -> None:
    if progress is not None:
        progress(fraction, message)


def _unique(items: list[str]) -> list[str]:
    seen: list[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen
