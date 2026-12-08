"""PDF-макет: растр у потрібній роздільності і текстовий шар без розпізнавання.

Макет від дизайнера чи друкарні зазвичай векторний. Тоді:
• текст, не переведений у криві, береться з PDF буква в букву, разом із жирністю шрифту;
• текст у кривих рендериться так, щоб навіть дрібний склад мав достатньо пікселів для OCR.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
from dataclasses import dataclass

import numpy as np

from label_audit.models import OcrWord
from label_audit.textnorm import meaningful_text, normalize_token

log = logging.getLogger("label_audit")

# Довга сторона сторінки в пікселях. 9000 px — це ~770 dpi для A4 і ~1100 dpi для A5.
PAGE_LONG_SIDE_PX = 9000
MIN_DPI = 300
MAX_DPI = 1200
# Для виділеної області: скільки пікселів по довгій стороні і скільки dpi щонайбільше.
REGION_LONG_SIDE_PX = 7000
REGION_MAX_DPI = 2400

_BOLD_NAME = re.compile(r"bold|black|heavy|semibold|demibold|extrabold|ultrabold|\bsb\b|-sb|-b\b", re.IGNORECASE)


@dataclass
class PdfPage:
    image: np.ndarray
    scale: float  # пікселів на пункт PDF
    width_pt: float
    height_pt: float
    rotation: int


def _pdfium():
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover - пакет у залежностях
        raise RuntimeError("Щоб читати PDF, установіть пакет pypdfium2.") from exc
    return pdfium


def page_scale(width_pt: float, height_pt: float, long_side_px: int = PAGE_LONG_SIDE_PX) -> float:
    """Масштаб рендера: довга сторона ~long_side_px, але в межах MIN_DPI..MAX_DPI."""
    long_in = max(width_pt, height_pt, 1.0) / 72.0
    dpi = min(MAX_DPI, max(MIN_DPI, long_side_px / long_in))
    return dpi / 72.0


# Усі сторінки разом — не більше стількох мегапікселів, інакше великий PDF не влізе в пам’ять.
# На сервері з малою пам’яттю межу знижує змінна LABEL_AUDIT_MAX_MEGAPIXELS.
TOTAL_MEGAPIXELS = float(os.environ.get("LABEL_AUDIT_MAX_MEGAPIXELS", "") or 80)


def _render_bgr(page, scale: float, **kwargs):
    """Рендер одразу в 3-байтовий BGR: без проміжних копій RGBA → PIL → RGB (уполовину менше пам’яті)."""
    import pypdfium2.raw as raw

    return page.render(scale=scale, force_bitmap_format=raw.FPDFBitmap_BGR, **kwargs)


def _bitmap_bgr(bitmap) -> np.ndarray:
    """Копія растра pdfium у масив BGR (сам растр звільняє bitmap.close())."""
    return np.ascontiguousarray(bitmap.to_numpy()[:, :, :3])


def render_pages(path: str) -> list[PdfPage]:
    pdfium = _pdfium()
    document = pdfium.PdfDocument(path)
    pages: list[PdfPage] = []
    try:
        sizes = [document[index].get_size() for index in range(len(document))]
        scales = [page_scale(width, height) for width, height in sizes]
        total = sum(width * height * scale * scale for (width, height), scale in zip(sizes, scales))
        shrink = 1.0
        if total > TOTAL_MEGAPIXELS * 1e6:
            shrink = (TOTAL_MEGAPIXELS * 1e6 / total) ** 0.5
            log.info("PDF великий: роздільність зменшено в %.2f раза, щоб вистачило пам’яті", 1 / shrink)
        for index in range(len(document)):
            page = document[index]
            width_pt, height_pt = page.get_size()
            scale = max(150 / 72.0, scales[index] * shrink)
            bitmap = _render_bgr(page, scale)
            rgb = _bitmap_bgr(bitmap)
            pages.append(PdfPage(rgb, scale, width_pt, height_pt, page.get_rotation()))
            bitmap.close()
            page.close()
            log.info("PDF, сторінка %s: рендер %.0f dpi, %sx%s px", index + 1, scale * 72, rgb.shape[1], rgb.shape[0])
    finally:
        document.close()
    return pages


def render_region(
    path: str,
    page_index: int,
    box_px: tuple[int, int, int, int],
    base_scale: float,
) -> tuple[np.ndarray, float] | None:
    """Ділянка сторінки з вектора у високій роздільності.

    box_px — рамка у пікселях базового рендера цієї сторінки (без повороту).
    Повертає зображення і коефіцієнт «пікселів ділянки на піксель базового рендера».
    """
    pdfium = _pdfium()
    x, y, w, h = box_px
    if w <= 4 or h <= 4 or base_scale <= 0:
        return None
    document = pdfium.PdfDocument(path)
    try:
        if not 0 <= page_index < len(document):
            return None
        page = document[page_index]
        if page.get_rotation() % 360:
            # Рамку повернутої сторінки простіше взяти з базового растра.
            page.close()
            return None
        width_pt, height_pt = page.get_size()
        left = x / base_scale
        top = y / base_scale
        right = (x + w) / base_scale
        bottom = (y + h) / base_scale
        long_in = max(right - left, bottom - top, 1.0) / 72.0
        dpi = min(REGION_MAX_DPI, max(base_scale * 72.0, REGION_LONG_SIDE_PX / long_in))
        scale = dpi / 72.0
        crop = (
            max(0.0, left),
            max(0.0, height_pt - bottom),
            max(0.0, width_pt - right),
            max(0.0, top),
        )
        bitmap = _render_bgr(page, scale, crop=crop)
        bgr = _bitmap_bgr(bitmap)
        bitmap.close()
        page.close()
    finally:
        document.close()
    log.info("Виділена область PDF: рендер %.0f dpi, %sx%s px", scale * 72, bgr.shape[1], bgr.shape[0])
    return bgr, scale / base_scale


def _font_is_bold(raw, textpage, index: int) -> bool | None:
    weight = -1
    try:
        weight = int(raw.FPDFText_GetFontWeight(textpage, index))
    except Exception:  # pragma: no cover - стара pdfium
        weight = -1
    if weight >= 600:
        return True
    name = ""
    try:
        flags = ctypes.c_int(0)
        size = raw.FPDFText_GetFontInfo(textpage, index, None, 0, ctypes.byref(flags))
        if size > 0:
            buffer = ctypes.create_string_buffer(size)
            raw.FPDFText_GetFontInfo(textpage, index, buffer, size, ctypes.byref(flags))
            name = buffer.value.decode("utf-8", errors="replace")
    except Exception:  # pragma: no cover
        name = ""
    if name:
        base = name.split("+", 1)[-1]
        return bool(_BOLD_NAME.search(base))
    if weight > 0:
        return weight >= 600
    return None


def text_layer_words(path: str, pages: list[PdfPage], offsets: list[int], block_id: int = 40_000) -> list[OcrWord]:
    """Слова текстового шару в пікселях складеного растра (до повороту).

    Сторінки з полем /Rotate пропускаються: їх читає OCR.
    """
    pdfium = _pdfium()
    import pypdfium2.raw as raw

    words: list[OcrWord] = []
    document = pdfium.PdfDocument(path)
    try:
        for index in range(min(len(document), len(pages))):
            info = pages[index]
            if info.rotation % 360:
                continue
            page = document[index]
            textpage = page.get_textpage()
            try:
                words.extend(
                    _page_words(raw, textpage, info, offsets[index] if index < len(offsets) else 0, index, block_id)
                )
            finally:
                textpage.close()
                page.close()
    finally:
        document.close()
    return words


def _page_words(raw, textpage, info: PdfPage, y_offset: int, page_index: int, block_id: int) -> list[OcrWord]:
    handle = textpage.raw
    count = raw.FPDFText_CountChars(handle)
    words: list[OcrWord] = []
    line = 0
    chars: list[tuple[str, tuple[float, float, float, float], bool | None]] = []

    def flush() -> None:
        if not chars:
            return
        text = "".join(ch for ch, _box, _bold in chars)
        boxes = [box for _ch, box, _bold in chars if box[2] > box[0] and box[3] > box[1]]
        flags = [bold for ch, _box, bold in chars if ch.isalpha() and bold is not None]
        chars.clear()
        if not boxes or not meaningful_text(text):
            return
        norm = normalize_token(text)
        if not norm:
            return
        left = min(box[0] for box in boxes)
        bottom = min(box[1] for box in boxes)
        right = max(box[2] for box in boxes)
        top = max(box[3] for box in boxes)
        scale = info.scale
        x = left * scale
        y = (info.height_pt - top) * scale + y_offset
        w = max(1.0, (right - left) * scale)
        h = max(1.0, (top - bottom) * scale)
        bold = None
        if flags:
            bold = sum(flags) / len(flags) >= 0.6
        words.append(
            OcrWord(
                text=text,
                norm=norm,
                conf=99.0,
                bbox=(int(round(x)), int(round(y)), int(round(w)), int(round(h))),
                block_id=block_id,
                line_id=f"pdf{page_index}-l{line}",
                font_bold=bold,
            )
        )

    left = ctypes.c_double()
    right = ctypes.c_double()
    bottom = ctypes.c_double()
    top = ctypes.c_double()
    pending_space = False
    for index in range(count):
        code = raw.FPDFText_GetUnicode(handle, index)
        char = chr(code) if code else ""
        if char in {"\r", "\n"}:
            flush()
            pending_space = False
            line += 1
            continue
        if char == "\u00ad":
            continue
        if not char or char.isspace() or char in {"\u00a0", "\ufffe", "\u0002"}:
            generated = False
            try:
                generated = bool(raw.FPDFText_IsGenerated(handle, index))
            except Exception:  # pragma: no cover
                generated = False
            if generated and char == " ":
                # Пробіл, який pdfium домалював сам. Справжній він лише при помітному проміжку.
                pending_space = True
            else:
                flush()
                pending_space = False
            continue
        box = (0.0, 0.0, 0.0, 0.0)
        if raw.FPDFText_GetCharBox(handle, index, ctypes.byref(left), ctypes.byref(right), ctypes.byref(bottom), ctypes.byref(top)):
            box = (left.value, bottom.value, right.value, top.value)
        if chars and box[2] > box[0]:
            prev = chars[-1][1]
            size = max(prev[3] - prev[1], prev[2] - prev[0], box[3] - box[1], box[2] - box[0], 1.0)
            gap_x = max(0.0, box[0] - prev[2], prev[0] - box[2])
            gap_y = max(0.0, box[1] - prev[3], prev[1] - box[3])
            gap = max(gap_x, gap_y)
            if pending_space and gap > size * 0.18:
                flush()
            elif gap > size * 6:
                # Далекий стрибок без переводу рядка: це вже інший рядок чи інший блок.
                flush()
                line += 1
        pending_space = False
        chars.append((char, box, _font_is_bold(raw, handle, index) if char.isalpha() else None))
    flush()
    return words


def coverage(words: list[OcrWord], reference_norms: list[str]) -> float:
    """Яка частка довгих слів еталона є в текстовому шарі PDF."""
    long_refs = [norm for norm in reference_norms if len(norm) >= 4]
    if not long_refs:
        return 0.0
    present = {word.norm for word in words}
    return sum(1 for norm in long_refs if norm in present) / len(long_refs)
