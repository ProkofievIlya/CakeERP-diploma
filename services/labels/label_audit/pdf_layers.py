"""Шари макета: увесь друк, лише вектор (текст, лінії, заливки) і місця фото.

Для звірки «макет у макет» і для перекладу. Фото й растрові орнаменти
прибираються з окремого рендера, тоді зміна фото не ховає зміну тексту,
а текст над фото читається без фону.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field

import cv2
import numpy as np

log = logging.getLogger("label_audit.layers")

PDF_EXTENSIONS = {".pdf"}
RASTER_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
LAYOUT_EXTENSIONS = PDF_EXTENSIONS | RASTER_EXTENSIONS
POINTS_PER_MM = 72.0 / 25.4


@dataclass
class LayoutRender:
    """Одна сторінка макета в пікселях (BGR)."""

    path: str
    page_index: int
    dpi: float
    full: np.ndarray
    vector: np.ndarray | None  # None — макет растровий, шари не розділити
    image_boxes: list[tuple[int, int, int, int]] = field(default_factory=list)  # x, y, w, h у пікселях
    width_mm: float = 0.0
    height_mm: float = 0.0
    page_count: int = 1
    is_pdf: bool = False

    @property
    def size_px(self) -> tuple[int, int]:
        return self.full.shape[1], self.full.shape[0]


def file_digest(path: str, length: int = 12) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()[:length]


def _pdfium():
    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as raw
    except ImportError as exc:  # pragma: no cover - пакет у залежностях
        raise RuntimeError("Щоб читати PDF, установіть пакет pypdfium2.") from exc
    return pdfium, raw


def pdf_page_count(path: str) -> int:
    pdfium, _raw = _pdfium()
    document = pdfium.PdfDocument(path)
    try:
        return len(document)
    finally:
        document.close()


def _image_objects(raw, page_handle) -> list[tuple]:
    """Усі растрові об’єкти сторінки: (батьківський контейнер, чи це форма, об’єкт)."""
    found: list[tuple] = []

    def walk(container, is_form: bool, depth: int) -> None:
        if depth > 20:
            return
        count = raw.FPDFFormObj_CountObjects(container) if is_form else raw.FPDFPage_CountObjects(page_handle)
        for index in range(count - 1, -1, -1):
            obj = raw.FPDFFormObj_GetObject(container, index) if is_form else raw.FPDFPage_GetObject(page_handle, index)
            if not obj:
                continue
            kind = raw.FPDFPageObj_GetType(obj)
            if kind == raw.FPDF_PAGEOBJ_IMAGE:
                found.append((container, is_form, obj))
            elif kind == raw.FPDF_PAGEOBJ_FORM:
                walk(obj, True, depth + 1)

    walk(page_handle, False, 0)
    return found


def _object_box(raw, obj, height_pt: float, scale: float, width_px: int, height_px: int) -> tuple[int, int, int, int] | None:
    import ctypes

    left, bottom, right, top = (ctypes.c_float() for _ in range(4))
    if not raw.FPDFPageObj_GetBounds(obj, ctypes.byref(left), ctypes.byref(bottom), ctypes.byref(right), ctypes.byref(top)):
        return None
    x0 = max(0, int(np.floor(left.value * scale)))
    x1 = min(width_px, int(np.ceil(right.value * scale)))
    y0 = max(0, int(np.floor((height_pt - top.value) * scale)))
    y1 = min(height_px, int(np.ceil((height_pt - bottom.value) * scale)))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return x0, y0, x1 - x0, y1 - y0


def _render_page(pdfium, raw, path: str, page_index: int, scale: float, drop_images: bool):
    document = pdfium.PdfDocument(path)
    try:
        page = document[page_index]
        width_pt, height_pt = page.get_size()
        rotation = page.get_rotation() % 360
        boxes: list[tuple[int, int, int, int]] = []
        width_px = int(round(width_pt * scale))
        height_px = int(round(height_pt * scale))
        objects = _image_objects(raw, page.raw)
        if rotation == 0:
            for _container, _is_form, obj in objects:
                box = _object_box(raw, obj, height_pt, scale, width_px, height_px)
                if box is not None:
                    boxes.append(box)
        removed = 0
        if drop_images:
            for container, is_form, obj in objects:
                ok = raw.FPDFFormObj_RemoveObject(container, obj) if is_form else raw.FPDFPage_RemoveObject(page.raw, obj)
                if ok:
                    raw.FPDFPageObj_Destroy(obj)
                    removed += 1
        bitmap = page.render(scale=scale)
        rgb = np.array(bitmap.to_pil().convert("RGB"))
        bitmap.close()
        page.close()
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), boxes, (width_pt, height_pt), rotation, len(document), removed
    finally:
        document.close()


def render_vector_crops(
    path: str,
    boxes: list[tuple[int, int, int, int]],
    base_dpi: float,
    dpi: float,
    page_index: int = 0,
) -> list[np.ndarray | None]:
    """Ділянки векторного шару (без фото) у вищій роздільності.

    boxes — рамки в пікселях рендера base_dpi. Документ відкривається один раз на всі ділянки.
    Повернута сторінка (/Rotate) не підтримується — тоді всі ділянки None.
    """
    pdfium, raw = _pdfium()
    out: list[np.ndarray | None] = [None] * len(boxes)
    if not boxes:
        return out
    document = pdfium.PdfDocument(path)
    try:
        page = document[page_index]
        try:
            if page.get_rotation() % 360:
                return out
            width_pt, height_pt = page.get_size()
            for container, is_form, obj in _image_objects(raw, page.raw):
                ok = raw.FPDFFormObj_RemoveObject(container, obj) if is_form else raw.FPDFPage_RemoveObject(page.raw, obj)
                if ok:
                    raw.FPDFPageObj_Destroy(obj)
            k = 72.0 / base_dpi
            scale = dpi / 72.0
            for index, (x, y, w, h) in enumerate(boxes):
                left, top = max(0.0, x * k), max(0.0, y * k)
                right, bottom = min(width_pt, (x + w) * k), min(height_pt, (y + h) * k)
                if right - left < 0.5 or bottom - top < 0.5:
                    continue
                crop = (left, height_pt - bottom, width_pt - right, top)
                bitmap = page.render(scale=scale, crop=crop)
                rgb = np.array(bitmap.to_pil().convert("RGB"))
                bitmap.close()
                out[index] = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        finally:
            page.close()
    finally:
        document.close()
    return out


def load_layout(path: str, dpi: float = 300.0, page_index: int = 0, with_vector: bool = True) -> LayoutRender:
    """Рендер сторінки макета. Для PDF ще й окремий векторний шар без растрових об’єктів."""
    ext = os.path.splitext(path)[1].lower()
    if ext in PDF_EXTENSIONS:
        pdfium, raw = _pdfium()
        scale = dpi / 72.0
        full, boxes, (width_pt, height_pt), rotation, pages, _ = _render_page(pdfium, raw, path, page_index, scale, False)
        vector = None
        if with_vector:
            vector, _boxes, _size, _rot, _pages, removed = _render_page(pdfium, raw, path, page_index, scale, True)
            if vector.shape != full.shape:
                vector = None
            log.info("Векторний шар %s: прибрано растрових об’єктів %s", os.path.basename(path), removed)
        if rotation:
            log.info("Сторінка %s має поворот %s°: місця фото не визначено", os.path.basename(path), rotation)
        return LayoutRender(
            path=path,
            page_index=page_index,
            dpi=dpi,
            full=full,
            vector=vector,
            image_boxes=boxes,
            width_mm=width_pt / POINTS_PER_MM,
            height_mm=height_pt / POINTS_PER_MM,
            page_count=pages,
            is_pdf=True,
        )
    if ext in RASTER_EXTENSIONS:
        from label_audit.ocr_engine import load_bgr

        frames = load_bgr(path)
        if not frames:
            raise RuntimeError(f"Не вдалося відкрити «{os.path.basename(path)}».")
        image = frames[min(page_index, len(frames) - 1)]
        source_dpi = _raster_dpi(path) or dpi
        return LayoutRender(
            path=path,
            page_index=page_index,
            dpi=source_dpi,
            full=image,
            vector=None,
            image_boxes=[],
            width_mm=image.shape[1] / source_dpi * 25.4,
            height_mm=image.shape[0] / source_dpi * 25.4,
            page_count=len(frames),
            is_pdf=False,
        )
    raise RuntimeError(f"Формат «{ext}» не підтримується для макета.")


def _raster_dpi(path: str) -> float | None:
    try:
        from PIL import Image

        with Image.open(path) as image:
            info = image.info.get("dpi")
        if info and info[0] and float(info[0]) > 30:
            return float(info[0])
    except Exception:  # pragma: no cover - пошкоджені метадані
        return None
    return None


def text_layer(path: str, page_index: int = 0) -> str:
    """Живий текст PDF (якщо шрифти не переведені в криві). Порожньо — тексту немає."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in PDF_EXTENSIONS:
        return ""
    pdfium, _raw = _pdfium()
    document = pdfium.PdfDocument(path)
    try:
        if not 0 <= page_index < len(document):
            return ""
        page = document[page_index]
        textpage = page.get_textpage()
        try:
            text = textpage.get_text_range()
        finally:
            textpage.close()
            page.close()
    finally:
        document.close()
    return text.replace("\r\n", "\n").replace("\r", "\n")
