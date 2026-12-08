"""Читання тексту з макета етикетки.

Щільні білі поля (склад, таблиця харчової цінності) читаються збільшеними,
окремо від малюнка. Написи на фото й повернуті клапани розгортки
шукаються окремо. Повторне читання фрагмента — лише незалежна перевірка
спірного місця, без підказки очікуваного слова.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable

import cv2
import numpy as np

from label_audit.boldness import measure_stroke, measure_weight
from label_audit.models import OcrBlock, OcrWord
from label_audit.textnorm import meaningful_text, normalize_token

log = logging.getLogger("label_audit.ocr")

Progress = Callable[[float, str], None]
Cancel = Callable[[], bool]


def run_hidden(command: list[str], timeout: float) -> subprocess.CompletedProcess:
    """Tesseract працює без свого чорного вікна. На екрані лишається тільки ця програма."""
    kwargs: dict = {"capture_output": True, "timeout": timeout, "check": False}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(command, **kwargs)


class OcrError(RuntimeError):
    pass


def find_tesseract() -> str:
    """Спочатку копія всередині програми, потім те, що вже стоїть на комп’ютері."""
    from label_audit.paths import package_file
    from label_audit.prefs import tesseract_override

    bundled = package_file("tesseract", "tesseract.exe")
    if os.path.isfile(bundled):
        return bundled
    chosen = tesseract_override()
    if chosen:
        return chosen
    env = os.environ.get("TESSERACT_CMD", "").strip().strip('"')
    if env and os.path.isfile(env):
        return env
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    if getattr(sys, "frozen", False):
        raise OcrError("У папці програми немає Tesseract. Перевстановіть Labels цілком.")
    raise OcrError(
        "Не знайдено Tesseract OCR. Установіть його і за потреби вкажіть шлях у змінній TESSERACT_CMD."
    )


_REQUIRED_MODELS = ("ukr.traineddata", "rus.traineddata", "eng.traineddata", "osd.traineddata")


def _best_dir() -> str:
    """Папка з точнішими моделями tessdata_best, якщо її поставив Встановити.bat."""
    from label_audit.paths import package_file

    if os.environ.get("LABEL_AUDIT_FAST_MODELS", "").strip() == "1":
        return ""
    path = package_file("tessdata_best")
    if not os.path.isdir(path):
        return ""
    if not all(os.path.isfile(os.path.join(path, name)) for name in _REQUIRED_MODELS):
        return ""
    if not os.path.isfile(os.path.join(path, "configs", "tsv")):
        return ""
    return path


def tessdata_flavor() -> str:
    """«best» — точні моделі, «standard» — ті, що йдуть із програмою."""
    return "best" if _best_dir() else "standard"


def _tess_temp() -> str | None:
    from label_audit.winpath import ascii_temp_dir

    return ascii_temp_dir()


def tessdata_dir() -> str:
    from label_audit.paths import package_file
    from label_audit.winpath import ascii_dir

    best = _best_dir()
    if best:
        return ascii_dir(best)
    # LABELS_TESSDATA_DIR: системні мовні дані (у контейнері — пакети tesseract-ocr-ukr/rus/eng)
    path = os.environ.get("LABELS_TESSDATA_DIR", "").strip() or package_file("tessdata")
    required = ("ukr.traineddata", "rus.traineddata", "eng.traineddata", "osd.traineddata")
    missing = [name for name in required if not os.path.isfile(os.path.join(path, name))]
    if missing:
        raise OcrError(
            "Не вистачає мовних даних Tesseract: "
            + ", ".join(missing)
            + f". Очікувалась папка {path}."
        )
    configs = os.path.join(path, "configs", "tsv")
    if not os.path.isfile(configs):
        raise OcrError(f"У папці tessdata немає configs/tsv ({path}).")
    return ascii_dir(path)  # Tesseract не відкриває шляхів із кирилицею


def load_bgr(path: str) -> list[np.ndarray]:
    """Усі сторінки зображення. Звичайний JPEG — одна сторінка. PDF — сторінка на аркуш."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return _load_pdf(path)
    if ext in {".tif", ".tiff"}:
        try:
            from PIL import Image

            pages: list[np.ndarray] = []
            with Image.open(path) as pil:
                index = 0
                while True:
                    pil.seek(index)
                    rgb = pil.convert("RGB")
                    array = np.array(rgb)
                    pages.append(_honor_exif(path, cv2.cvtColor(array, cv2.COLOR_RGB2BGR)))
                    index += 1
                    if index >= getattr(pil, "n_frames", 1):
                        break
            if pages:
                return pages
        except Exception as exc:
            log.warning("Багатосторінковий TIFF не розібрано (%s), читаю як одне зображення", exc)
    data = np.fromfile(path, dtype=np.uint8)
    # OpenCV 4 сам повертає JPEG за EXIF. Другий поворот перевернув би знімок назад.
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        from PIL import Image

        rgb = np.array(Image.open(path).convert("RGB"))
        image = _honor_exif(path, cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    return [image]


def _honor_exif(path: str, image: np.ndarray) -> np.ndarray:
    """Телефон пише знімок боком і кладе поворот в EXIF. Показуємо його так, як знято."""
    try:
        from PIL import Image

        with Image.open(path) as pil:
            orientation = int(pil.getexif().get(274, 1) or 1)
    except Exception:
        return image
    turns = {3: 2, 6: 1, 8: 3}.get(orientation)
    if turns:
        return _rotate_cw(image, turns)
    if orientation == 2:
        return cv2.flip(image, 1)
    if orientation == 4:
        return cv2.flip(image, 0)
    return image


def _load_pdf(path: str) -> list[np.ndarray]:
    """Сторінки PDF. Роздільність підбирається під розмір сторінки, щоб дрібний склад мав досить пікселів."""
    from label_audit.pdf_source import render_pages

    try:
        pages = [page.image for page in render_pages(path)]
    except RuntimeError as exc:
        raise OcrError(str(exc)) from exc
    if not pages:
        raise OcrError("У PDF немає сторінок.")
    return pages


def stack_pages(pages: list[np.ndarray], gap: int = 56) -> tuple[np.ndarray, list[int]]:
    """Склеює сторінки згори вниз. Другий результат — зсув Y кожної сторінки."""
    if len(pages) == 1:
        return pages[0], [0]
    width = max(page.shape[1] for page in pages)
    height = sum(page.shape[0] for page in pages) + gap * (len(pages) - 1)
    canvas = np.full((height, width, 3), 255, np.uint8)
    offsets = []
    y = 0
    for page in pages:
        offsets.append(y)
        h, w = page.shape[:2]
        canvas[y : y + h, 0:w] = page
        y += h + gap
    return canvas, offsets


# Мови для читання коротких фрагментів (підвал, дрібний друк). Ставляться в recognize().
_TEXT_LANGUAGES = ["ukr+eng"]


def recognize(
    image: np.ndarray,
    languages: str,
    search_rotations: bool,
    progress: Progress | None = None,
    cancel: Cancel | None = None,
) -> list[OcrBlock]:
    def report(fraction: float, message: str) -> None:
        if progress:
            progress(fraction, message)

    def stopped() -> bool:
        return bool(cancel and cancel())

    tess = find_tesseract()
    data_dir = tessdata_dir()
    _FAILURES[0] = 0
    _TEXT_LANGUAGES[0] = languages if languages and languages != "auto" else "ukr+eng"
    report(0.06, "Шукаю текстові поля на макеті")
    panels = _find_panels(image)
    for box in _find_turned_tables(image):
        if any(_overlap_fraction(box, (panel.x, panel.y, panel.w, panel.h)) > 0.55 for panel in panels):
            continue
        x, y, w, h = box
        crop = image[y : y + h, x : x + w]
        if crop.size == 0:
            continue
        panels.append(_Panel(x, y, w, h, crop.copy(), "table"))
    if not panels:
        panels = [_Panel(0, 0, image.shape[1], image.shape[0], image.copy(), "page")]
    panels = _expand_columns(panels)
    report(0.1, f"Текстових полів: {len(panels)}")

    blocks: list[OcrBlock] = []
    gap_budget = [16]
    for index, panel in enumerate(panels):
        if stopped():
            break
        report(0.1 + 0.55 * index / max(1, len(panels)), f"Читаю поле {index + 1} із {len(panels)}")
        words = _read_panel(
            panel,
            languages,
            search_rotations,
            tess,
            data_dir,
            block_id=index,
        )
        if not stopped():
            words = _add_missing_words(
                words,
                _read_gap_lines(panel, words, languages, tess, data_dir, index, gap_budget),
            )
        if words:
            blocks.append(OcrBlock(block_id=index, words=words, origin=panel.origin))
        head = _address_head_words(panel, languages, tess, data_dir, index)
        if head:
            blocks.append(OcrBlock(block_id=20_000 + index, words=head, origin="address"))

    if not stopped():
        report(0.7, "Шукаю написи поза текстовими полями і повернутий текст")
        sparse = _sparse_pass(
            image,
            panels,
            languages,
            search_rotations,
            tess,
            data_dir,
            block_id=len(blocks),
        )
        if sparse:
            blocks.append(OcrBlock(block_id=len(blocks), words=sparse, origin="artwork"))
        for strip_index, strip_words in enumerate(
            _read_fine_strips(image, panels, languages, tess, data_dir)
        ):
            blocks.append(OcrBlock(block_id=30_000 + strip_index, words=strip_words, origin="fine"))
    if not stopped():
        report(0.78, "Читаю клітинки таблиці за лінійками")
        table_words = _read_ruled_tables(image, tess, data_dir)
        if table_words:
            blocks.append(OcrBlock(block_id=10_000, words=table_words, origin="nutrition"))
        fine = _read_fine_print(image, tess, data_dir)
        if fine:
            blocks.append(OcrBlock(block_id=10_001, words=fine, origin="fine"))
    if not stopped():
        _repair_latin_slips(image, blocks, languages, tess, data_dir)
    report(0.82, "Текст макета прочитано")
    return blocks


def _find_fine_strips(image: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Вузька колонка дрібного тексту на рівному світлому клапані.

    Адреса й телефон на цих макетах стоять боком і не потрапляють у білий круг.
    """
    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    longest = max(height, width)
    if min(height, width) < 80:
        return []
    scale = 1400 / longest if longest > 1400 else 1.0
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    if min(small.shape) < 31:
        return []
    blur = cv2.medianBlur(small, 15).astype(np.float32)
    mean = cv2.blur(blur, (31, 31))
    variance = cv2.blur(blur * blur, (31, 31)) - mean * mean
    flat = np.sqrt(np.maximum(variance, 0)) < 16
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    ink = cv2.morphologyEx(small, cv2.MORPH_BLACKHAT, kernel) > 14
    mask = (ink & flat & (blur > 150) & (blur < 245)).astype(np.uint8) * 255
    joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 15)))
    contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[tuple[int, int, int, int]] = []
    page = float(height * width)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        x, y, w, h = cv2.boundingRect(contour)
        if min(w, h) < 18 or max(w, h) < 55 or h < w * 1.15:
            continue
        if w * h > small.shape[0] * small.shape[1] * 0.08:
            continue
        x0 = max(0, int(x / scale) - 28)
        y0 = max(0, int(y / scale) - 20)
        x1 = min(width, int((x + w) / scale) + 28)
        y1 = min(height, int((y + h) / scale) + 20)
        if min(x1 - x0, y1 - y0) < 70 or (x1 - x0) * (y1 - y0) > page * 0.08:
            continue
        boxes.append((x0, y0, x1 - x0, y1 - y0))
        if len(boxes) >= 4:
            break
    return boxes


def _strip_is_address(words: list[OcrWord]) -> bool:
    """Дрібний клапан приймаємо лише за впевненої кирилиці. Сміття з фото не дописуємо."""
    cyrillic = [word for word in words if _cyr_count(word.text) >= 4]
    if len(cyrillic) < 8:
        return False
    return sum(word.conf for word in cyrillic) / len(cyrillic) >= 80


def _read_fine_strips(image, panels, languages, tess, data_dir) -> list[list[OcrWord]]:
    found: list[list[OcrWord]] = []
    for index, box in enumerate(_find_fine_strips(image)):
        if any(
            _overlap_fraction(box, (panel.x, panel.y, panel.w, panel.h)) > 0.45 and panel.w * panel.h > 80_000
            for panel in panels
        ):
            continue
        x, y, w, h = box
        crop = image[y : y + h, x : x + w]
        if crop.size == 0:
            continue
        panel = _Panel(x, y, w, h, crop, "fine")
        angles = (3, 1, 0) if h >= w else (0, 1, 3)
        for turns in angles:
            rotated = _rotate_cw(crop, turns)
            prepared, _stroke, scale = _prepare_for_reading(rotated, target_width=2400, max_scale=5.0)
            raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=6)
            words = _words_from_tsv(
                raw,
                prepared,
                scale,
                turns,
                panel,
                30_000 + index,
                measure=False,
                frame_size=(w, h),
            )
            if _strip_is_address(words):
                found.append(words)
                break
        if len(found) >= 2:
            break
    return found


def _read_fine_print(image: np.ndarray, tess: str, data_dir: str) -> list[OcrWord]:
    """Нижня частина текстового поля: таблиця, телефон і цифри під штрихкодом."""
    words: list[OcrWord] = []
    for panel in _find_panels(image):
        if panel.h < 320:
            continue
        if _panel_is_white(panel):
            continue
        y0 = panel.y + int(panel.h * 0.58)
        y1 = min(image.shape[0], panel.y + panel.h + 30)
        x0, x1 = panel.x, min(image.shape[1], panel.x + panel.w)
        if y1 - y0 < 40:
            continue
        crop = image[y0:y1, x0:x1]
        bbox = (x0, y0, x1 - x0, y1 - y0)
        text = _tesseract_text(crop, tess, data_dir, psm=6, scale=2.0)
        words.extend(_fine_tokens(text, bbox))
        # Більше — лише короткі дроби на зразок 8,9, які на 2× злипаються в 89.
        closer = _tesseract_text(crop, tess, data_dir, psm=6, scale=2.6)
        # 3,2× повертає кому в «34,9», яку на 2× Tesseract губить.
        closer += "\n" + _tesseract_text(crop, tess, data_dir, psm=6, scale=3.2)
        known = {word.norm for word in words}
        for word in _fine_tokens(closer, bbox, short_only=True):
            longer = [item for item in known if item.startswith(word.norm) and len(item) == len(word.norm) + 1]
            if longer:
                words = [item for item in words if item.norm not in longer]
                known.difference_update(longer)
            elif any(word.norm.startswith(item) or item.startswith(word.norm) for item in known):
                continue
            known.add(word.norm)
            words.append(word)
    words.extend(_barcode_words(image))
    return words


def _fine_tokens(text: str, bbox: tuple[int, int, int, int], short_only: bool = False) -> list[OcrWord]:
    found: list[str] = []
    for item in re.findall(r"\d+[.,]\d+", text):
        item = item.replace(".", ",")
        item = _trim_glued_unit(item)
        if short_only and not re.fullmatch(r"\d{1,2},\d", item):
            continue
        found.append(item)
    words: list[OcrWord] = []
    seen: set[str] = set()
    for piece in found:
        norm = normalize_token(piece)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        words.append(
            OcrWord(
                text=piece,
                norm=norm,
                conf=76.0,
                bbox=bbox,
                block_id=10_001,
                line_id=f"fine-{norm}",
                stroke=None,
            )
        )
    return words


def _barcode_words(image: np.ndarray) -> list[OcrWord]:
    """EAN читає декодер штрихкоду: OCR плутає сусідні штрихи."""
    detector = cv2.barcode.BarcodeDetector()
    try:
        ok, decoded, _types, points = detector.detectAndDecodeWithType(image)
    except cv2.error:
        return []
    if not ok or points is None:
        return []
    words: list[OcrWord] = []
    codes = _as_sequence(decoded)
    kinds = _as_sequence(_types)
    for index, (code, polygon) in enumerate(zip(codes, points)):
        digits = re.sub(r"\D", "", str(code))
        kind = str(kinds[index]).upper() if index < len(kinds) else ""
        if not _barcode_acceptable(digits, kind, str(code)):
            continue
        polygon = np.asarray(polygon, dtype=np.float32).reshape(-1, 2)
        x0 = max(0, int(polygon[:, 0].min()))
        y0 = max(0, int(polygon[:, 1].min()))
        x1 = min(image.shape[1], int(polygon[:, 0].max()) + 1)
        y1 = min(image.shape[0], int(polygon[:, 1].max()) + 1)
        shown = digits or re.sub(r"\s+", "", str(code))
        words.append(
            OcrWord(
                text=shown,
                norm=normalize_token(shown),
                conf=99.0,
                bbox=(x0, y0, max(1, x1 - x0), max(1, y1 - y0)),
                block_id=10_001,
                line_id=f"barcode-{shown}",
                stroke=None,
            )
        )
    return words


def _panel_is_white(panel) -> bool:
    gray = cv2.cvtColor(panel.image, cv2.COLOR_BGR2GRAY)
    return float(np.median(gray)) >= 242


def _read_ruled_tables(image: np.ndarray, tess: str, data_dir: str) -> list[OcrWord]:
    """Клітинки таблиць із лінійками. Кома в 4,9 і 7,8 ставиться за точкою між цифрами."""
    words: list[OcrWord] = []
    for panel in _find_panels(image):
        words.extend(_table_words_in_panel(panel, tess, data_dir))
    return words


def _table_words_in_panel(panel, tess: str, data_dir: str) -> list[OcrWord]:
    if not _panel_is_white(panel):
        return []
    # На крузі таблиця лежить боком. Беремо поворот, де лінійок-рядків найбільше.
    best_image = None
    best_rows: list[int] = []
    best_cols: list[int] = []
    best_turns = 0
    for turns in (0, 1, 3, 2):
        rotated = _rotate_cw(panel.image, turns)
        rows, cols = _ruled_grid(rotated)
        if len(rows) < 4 or len(cols) < 2:
            continue
        if len(rows) > len(best_rows):
            best_image, best_rows, best_cols, best_turns = rotated, rows, cols, turns
    if best_image is None:
        return []
    words: list[OcrWord] = []
    for row_index in range(len(best_rows) - 1):
        for col_index in range(len(best_cols) - 1):
            top, bottom = best_rows[row_index] + 2, best_rows[row_index + 1] - 1
            left, right = best_cols[col_index] + 2, best_cols[col_index + 1] - 1
            if bottom - top < 8 or right - left < 8:
                continue
            cell = best_image[top:bottom, left:right]
            value_column = col_index == len(best_cols) - 2
            pieces = _read_value_cell(cell, tess, data_dir) if value_column else _read_label_cell(cell, tess, data_dir)
            local = _map_box_from_rotation((left, top, right - left, bottom - top), best_turns, panel.w, panel.h)
            bbox = _clip_box(
                (panel.x + local[0], panel.y + local[1], local[2], local[3]),
                panel.x + panel.w,
                panel.y + panel.h,
            )
            for piece_index, piece in enumerate(pieces):
                norm = normalize_token(piece)
                if not norm:
                    continue
                words.append(
                    OcrWord(
                        text=piece,
                        norm=norm,
                        conf=84.0,
                        bbox=bbox,
                        block_id=10_000,
                        line_id=f"cell-{row_index}-{col_index}-{piece_index}",
                        stroke=None,
                    )
                )
    return words


def _ruled_grid(image: np.ndarray) -> tuple[list[int], list[int]]:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    edges = cv2.Canny(gray, 60, 160)
    min_len = max(80, image.shape[1] // 8)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=40, minLineLength=min_len, maxLineGap=5)
    if lines is None:
        return [], []
    horizontal: list[tuple[int, int, int]] = []
    vertical: list[tuple[int, int, int]] = []
    for item in lines:
        x1, y1, x2, y2 = [int(value) for value in np.array(item).reshape(-1)[:4]]
        if abs(y1 - y2) < 4 and abs(x2 - x1) > 90:
            horizontal.append((int((y1 + y2) / 2), min(x1, x2), max(x1, x2)))
        if abs(x1 - x2) < 4 and abs(y2 - y1) > 28:
            vertical.append((int((x1 + x2) / 2), min(y1, y2), max(y1, y2)))
    return _table_grid(horizontal, vertical)


def _table_grid(horizontal: list[tuple[int, int, int]], vertical: list[tuple[int, int, int]]):
    if len(vertical) < 2 or len(horizontal) < 4:
        return [], []
    columns = sorted(vertical)
    best = None
    for start in range(len(columns)):
        group = [columns[start]]
        for item in columns[start + 1 :]:
            if item[0] - group[-1][0] < 14:
                continue
            if item[0] - group[0][0] > 520:
                break
            overlap = min(group[0][2], item[2]) - max(group[0][1], item[1])
            if overlap > 40:
                group.append(item)
        if len(group) >= 2 and (best is None or len(group) > len(best)):
            best = group
    if best is None:
        return [], []
    left, right = best[0][0], best[-1][0]
    top, bottom = min(item[1] for item in best), max(item[2] for item in best)
    ys = []
    for y, x0, x1 in sorted(horizontal):
        if y < top - 8 or y > bottom + 8:
            continue
        if min(x1, right) - max(x0, left) < (right - left) * 0.45:
            continue
        if not ys or y - ys[-1] > 28:
            ys.append(y)
    xs = []
    for x, _y0, _y1 in best:
        if not xs or x - xs[-1] > 14:
            xs.append(x)
    return ys, xs


_LABEL_STEMS = ("енерг", "жир", "насич", "вуглев", "цукр", "біл", "сіль", "пожив", "продукт", "цін", "ккал", "кдж")


def _read_label_cell(cell: np.ndarray, tess: str, data_dir: str) -> list[str]:
    text = _tesseract_text(cell, tess, data_dir, psm=6, scale=4.0)
    kept = []
    for piece in text.split():
        norm = normalize_token(piece)
        if any(stem in norm for stem in _LABEL_STEMS):
            kept.append(piece)
    return kept


def _read_value_cell(cell: np.ndarray, tess: str, data_dir: str) -> list[str]:
    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY) if cell.ndim == 3 else cell
    pieces: list[str] = []
    for band in _ink_bands(gray):
        plain = _tesseract_text(band, tess, data_dir, psm=7, scale=6.0)
        decimals = [_trim_glued_unit(item) for item in re.findall(r"\d+,\d+", plain)]
        rebuilt = _trim_glued_unit(_decimal_from_glyphs(band, tess, data_dir))
        if decimals and rebuilt:
            if decimals[0] == rebuilt or decimals[0].startswith(rebuilt):
                pieces.append(rebuilt)
            elif _same_shape(decimals[0], rebuilt):
                # «554,7» і «334,7»: прочитання розійшлися в цифрах. Вирішують цифрові прочитання.
                pieces.append(_vote_number(band, tess, data_dir, [decimals[0], rebuilt]))
            elif rebuilt.startswith(decimals[0]) or "," in decimals[0]:
                pieces.append(decimals[0])
        elif decimals:
            pieces.append(decimals[0])
        elif re.fullmatch(r"\d{1,4},\d", rebuilt or ""):
            pieces.append(rebuilt)
    return pieces


_NUMBER_CHARS = "0123456789,.%()-/:"


def _same_shape(first: str, second: str) -> bool:
    """Однакова довжина й кома на тому ж місці — різняться лише цифри."""
    return (
        len(first) == len(second)
        and first != second
        and all((a == ",") == (b == ",") for a, b in zip(first, second))
    )


def _digit_readings(band: np.ndarray, tess: str, data_dir: str) -> list[str]:
    """Прочтення лише цифрами в різному масштабі й бінаризації.

    Словник букв не підштовхує «3» до «5»: на дрібній вузькій цифрі мовна модель часто
    читає «554,7» замість «334,7», а цифрова — правильно в будь-якому масштабі.
    """
    readings: list[str] = []
    gray = band if band.ndim == 2 else cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
    otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    for image, scale in ((gray, 4.0), (gray, 8.0), (otsu, 6.0)):
        text = _tesseract_text(image, tess, data_dir, psm=7, scale=scale, whitelist="0123456789,")
        found = re.findall(r"\d+,\d+", text)
        if found:
            readings.append(_trim_glued_unit(found[0]))
    return readings


def _vote_number(band: np.ndarray, tess: str, data_dir: str, candidates: list[str]) -> str:
    """Більшість голосів серед прочитань. Нічия — поглифове прочитання (останній кандидат)."""
    from collections import Counter

    votes = Counter(candidates)
    votes.update(_digit_readings(band, tess, data_dir))
    best = max(votes.values())
    leaders = [item for item, count in votes.items() if count == best]
    return candidates[-1] if candidates[-1] in leaders else leaders[0]


def _trim_glued_unit(number: str) -> str:
    """«23,41» — це 23,4 г: літеру «г» прочитано як одиницю.

    «0,01» і справжні соті на зразок «23,45» не обрізаємо.
    """
    if re.fullmatch(r"0,\d+", number or ""):
        return number
    match = re.fullmatch(r"(\d+,\d)1", number or "")
    if match:
        return match.group(1)
    return number or ""


def _barcode_acceptable(digits: str, kind: str, raw: str) -> bool:
    """EAN-13, EAN-8, UPC-A і буквено-цифровий Code 128. Сусідні штрихи OCR плутає."""
    kind = kind.upper()
    if len(digits) == 13:
        return True
    unknown = kind in {"", "NONE", "NULL"}
    if len(digits) == 8 and ("EAN" in kind or unknown):
        return True
    if len(digits) == 12 and ("UPC" in kind or unknown):
        return True
    if len(digits) == 14 and ("ITF" in kind or "GTIN" in kind):
        return True
    compact = re.sub(r"\s+", "", raw)
    return "CODE" in kind and len(compact) >= 4 and bool(re.search(r"[A-Za-z0-9]", compact))


def _ink_bands(gray: np.ndarray) -> list[np.ndarray]:
    mask = gray < 170
    rows = np.where(mask.sum(axis=1) > 3)[0]
    if len(rows) == 0:
        return []
    breaks = np.where(np.diff(rows) > 2)[0]
    starts = [int(rows[0])] + [int(rows[index + 1]) for index in breaks]
    ends = [int(rows[index]) for index in breaks] + [int(rows[-1])]
    bands = []
    height = gray.shape[0]
    for start, end in zip(starts, ends):
        if end - start >= 6:
            bands.append(gray[max(0, start - 3) : min(height, end + 4)])
    return bands or [gray]


def _decimal_from_glyphs(gray: np.ndarray, tess: str, data_dir: str) -> str:
    """Збирає 4,9 з двох цифр і низької точки між ними. Tesseract точку часто губить."""
    height, width = gray.shape[:2]
    if height < 6 or width < 10:
        return ""
    up = cv2.resize(gray, None, fx=6, fy=6, interpolation=cv2.INTER_CUBIC)
    ink = cv2.threshold(up, 180, 255, cv2.THRESH_BINARY_INV)[1]
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(ink, 8)
    comps = []
    for index in range(1, count):
        x, y, w, h, area = [int(value) for value in stats[index]]
        if area < 20 or h < 8:
            continue
        comps.append((x, y, w, h, area))
    if len(comps) < 2:
        return ""
    heights = sorted(item[3] for item in comps)
    median_h = heights[len(heights) // 2]
    digits = [item for item in comps if item[3] >= median_h * 0.72 and item[2] > 6]
    commas = [item for item in comps if item not in digits and item[3] < median_h * 0.5]
    digits.sort()
    chars: list[str] = []
    accepted: list[tuple[int, int, int, int, int]] = []
    for comp in digits:
        x, y, w, h, _area = comp
        if accepted:
            gap = x - (accepted[-1][0] + accepted[-1][2])
            if gap > accepted[-1][2] * 0.75:
                break
        glyph = up[max(0, y - 2) : y + h + 2, max(0, x - 2) : x + w + 2]
        padded = np.full((glyph.shape[0] + 40, glyph.shape[1] + 40), 255, np.uint8)
        padded[20 : 20 + glyph.shape[0], 20 : 20 + glyph.shape[1]] = glyph
        char = _tesseract_text(padded, tess, data_dir, psm=8, scale=2.0, whitelist="0123456789")
        if len(char) != 1 or not char.isdigit():
            char = _tesseract_text(padded, tess, data_dir, psm=8, scale=1.0)
            char = char[:1]
        if len(char) != 1 or not char.isdigit():
            if chars:
                break
            continue
        chars.append(char)
        accepted.append(comp)
        if len(chars) == 6:
            break
    if len(chars) < 2:
        return ""
    number = []
    for index, char in enumerate(chars):
        if index:
            previous = accepted[index - 1]
            current = accepted[index]
            gap_left = previous[0] + previous[2]
            gap_right = current[0]
            baseline = current[1] + current[3]
            if any(
                gap_left - 4 < item[0] + item[2] / 2 < gap_right + 4 and item[1] > baseline - current[3] * 0.55
                for item in commas
            ):
                number.append(",")
        number.append(char)
    return "".join(number)


def _tesseract_text(
    image: np.ndarray,
    tess: str,
    data_dir: str,
    psm: int,
    scale: float = 1.0,
    whitelist: str = "",
) -> str:
    if image.size == 0:
        return ""
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if scale > 1.01:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    from label_audit.tess_runtime import read_text

    text_langs = "eng" if whitelist else _TEXT_LANGUAGES[0]
    remembered = read_text(image, text_langs, data_dir, psm, whitelist)
    if remembered is not None:
        return remembered
    fd, png_path = tempfile.mkstemp(suffix=".png", dir=_tess_temp())
    os.close(fd)
    out_base = png_path[:-4]
    try:
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            return ""
        encoded.tofile(png_path)
        command = [
            tess,
            png_path,
            out_base,
            "-l",
            text_langs,
            "--tessdata-dir",
            data_dir,
            "--oem",
            "1",
            "--psm",
            str(psm),
        ]
        if whitelist:
            command.extend(["-c", f"tessedit_char_whitelist={whitelist}"])
        run_hidden(command, 60)
        txt_path = out_base + ".txt"
        if not os.path.isfile(txt_path):
            return ""
        with open(txt_path, encoding="utf-8", errors="replace") as handle:
            return " ".join(handle.read().split())
    except subprocess.TimeoutExpired:
        return ""
    finally:
        for path in (png_path, out_base + ".txt"):
            try:
                os.remove(path)
            except OSError:
                pass


class _Panel:
    def __init__(self, x: int, y: int, w: int, h: int, image: np.ndarray, origin: str) -> None:
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.image = image
        self.origin = origin

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h


def _find_turned_tables(image: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Таблиця харчової цінності, що лежить на боці на блідому тлі.

    Лінійки рядків стають вертикальними. Білий круг зі своєю таблицею вже
    читається окремо: рамку, яка майже вся всередині знайденого поля, відсіює виклик.
    """
    height, width = image.shape[:2]
    if min(height, width) < 180:
        return []
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    longest = max(height, width)
    scale = 1600 / longest if longest > 1600 else 1.0
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    blur_size = 21 if min(small.shape) >= 21 else 5
    if blur_size % 2 == 0:
        blur_size += 1
    background = cv2.medianBlur(small, blur_size).astype(np.float32)
    window = 31 if min(small.shape) >= 31 else blur_size
    local = cv2.blur(background, (window, window))
    variance = cv2.blur(background * background, (window, window)) - local * local
    flat = (np.sqrt(np.maximum(variance, 0)) < 14).astype(np.uint8) * 255
    edges = cv2.bitwise_and(cv2.Canny(small, 30, 110), flat)
    min_len = max(48, small.shape[0] // 12)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=40, minLineLength=min_len, maxLineGap=14)
    if lines is None:
        return []
    vertical: list[tuple[int, int, int]] = []
    for item in lines:
        x1, y1, x2, y2 = [int(value) for value in np.array(item).reshape(-1)[:4]]
        if abs(x1 - x2) < 5 and abs(y2 - y1) >= min_len:
            vertical.append((int((x1 + x2) / 2), min(y1, y2), max(y1, y2)))
    vertical.sort()
    boxes: list[tuple[int, int, int, int, int]] = []
    index = 0
    while index < len(vertical):
        group = [vertical[index]]
        nxt = index + 1
        while nxt < len(vertical) and vertical[nxt][0] - group[0][0] <= int(420 * scale):
            if vertical[nxt][0] - group[-1][0] >= max(8, int(14 * scale)):
                group.append(vertical[nxt])
            nxt += 1
        if len(group) >= 6:
            box = _turned_table_box(group, scale, width, height, gray)
            if box is not None:
                boxes.append((len(group),) + box)
        index = nxt
    boxes.sort(key=lambda item: item[0], reverse=True)
    kept: list[tuple[int, int, int, int]] = []
    for _count, x, y, w, h in boxes:
        if any(_iou((x, y, w, h), other) > 0.4 for other in kept):
            continue
        kept.append((x, y, w, h))
        if len(kept) >= 2:
            break
    return kept


def _extend_to_ink(gray: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> tuple[int, int]:
    """Добирає колонку цифр, яка стоїть одразу біля лінійок, але не малюнок далі."""
    height, width = gray.shape[:2]
    y0, y1 = max(0, y0), min(height, y1)
    if y1 - y0 < 20 or x1 <= x0:
        return x0, x1
    band = gray[y0:y1]
    median = float(np.median(band[:, x0:x1])) if x1 > x0 else float(np.median(band))
    ink = np.abs(band.astype(np.int16) - median) > 28
    density = ink.mean(axis=0)

    def walk(start: int, step: int, limit: int) -> int:
        x = start
        empty = 0
        for _ in range(limit):
            nxt = x + step
            if nxt < 0 or nxt >= width:
                break
            if density[nxt] > 0.012:
                empty = 0
                x = nxt
            else:
                empty += 1
                if empty > 18:
                    break
                x = nxt
        return x

    return walk(x0, -1, 180), walk(x1, 1, 180)


def _turned_table_box(group, scale: float, width: int, height: int, gray: np.ndarray):
    xs = [item[0] for item in group]
    tops = [item[1] for item in group]
    bots = [item[2] for item in group]
    span = xs[-1] - xs[0]
    full_w = span / scale
    if not 80 <= full_w <= 560:
        return None
    band_top = sorted(tops)[len(tops) // 2]
    band_bot = sorted(bots)[len(bots) // 2]
    shared = [(top, bot) for top, bot in zip(tops, bots) if min(bot, band_bot) - max(top, band_top) > 40]
    if len(shared) < 6:
        return None
    full_h = (max(bot for _top, bot in shared) - min(top for top, _bot in shared)) / scale
    if not 180 <= full_h <= 1100:
        return None
    pad = 48
    y_top = min(top for top, _bot in shared)
    y_bot = max(bot for _top, bot in shared)
    x0 = max(0, int(xs[0] / scale) - pad)
    y0 = max(0, int(y_top / scale) - 80)
    x1 = min(width, int(xs[-1] / scale) + pad)
    y1 = min(height, int(y_bot / scale) + 80)
    x0, x1 = _extend_to_ink(gray, x0, y0, x1, y1)
    if x1 - x0 < 90 or y1 - y0 < 180:
        return None
    if (x1 - x0) * (y1 - y0) > width * height * 0.18:
        return None
    crop = gray[y0:y1, x0:x1]
    median = float(np.median(crop))
    if median < 50 or median >= 242:
        return None
    if float(crop.std()) > 55:
        return None
    return (x0, y0, x1 - x0, y1 - y0)


def _find_panels(image: np.ndarray) -> list[_Panel]:
    """Текстові поля на білому, кремовому й будь-якому іншому рівному кольорі."""
    panels = _find_white_panels(image)
    panels.extend(_find_contrast_panels(image))
    for extra in _find_color_panels(image):
        box = (extra.x, extra.y, extra.w, extra.h)
        if any(_overlap_fraction(box, (panel.x, panel.y, panel.w, panel.h)) > 0.6 for panel in panels):
            continue
        panels.append(extra)
    return _dedupe_panels(panels)


def _find_white_panels(image: np.ndarray) -> list[_Panel]:
    """Білий аркуш і білі круги. Тло сторінки, що торкається краю, відкидається."""
    white = cv2.inRange(image, (232, 232, 232), (255, 255, 255))
    closed = cv2.morphologyEx(white, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    interior = _clear_border(closed)
    if int(interior.sum()) < 2000:
        interior = closed
    panels = _white_components(image, interior)
    # Білі відблиски на малюнку з'єднують круг із тлом аркуша, і весь круг іде в тло.
    size = max(15, min(image.shape[:2]) // 150) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    cut = _clear_border(cv2.morphologyEx(closed, cv2.MORPH_OPEN, kernel))
    if int(cut.sum()) >= 2000:
        cut = cv2.bitwise_and(cv2.dilate(cut, kernel), closed)
        for panel in _white_components(image, cut):
            box = (panel.x, panel.y, panel.w, panel.h)
            if any(_iou(box, (other.x, other.y, other.w, other.h)) > 0.3 for other in panels):
                continue
            panels.append(panel)
    return panels[:12]


def _white_components(image: np.ndarray, interior: np.ndarray) -> list[_Panel]:
    height, width = image.shape[:2]
    contours, _ = cv2.findContours(interior, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)
    panels: list[_Panel] = []
    page_area = float(height * width)
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < 8000 or area > page_area * 0.72:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if min(w, h) < 48:
            continue
        pad = 6
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(width, x + w + pad), min(height, y + h + pad)
        roi = image[y0:y1, x0:x1].copy()
        mask = interior[y0:y1, x0:x1]
        mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
        roi[mask == 0] = (255, 255, 255)
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        dark = float(np.mean(gray < 150))
        if dark < 0.01 or dark > 0.5:
            continue
        panels.append(_Panel(x0, y0, x1 - x0, y1 - y0, roi, "panel"))
        if len(panels) >= 12:
            break
    return panels


def _find_contrast_panels(image: np.ndarray) -> list[_Panel]:
    """Смуги тексту на кремовому, зеленому й будь-якому іншому рівному тлі."""
    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    response = cv2.max(
        cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel),
        cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel),
    )
    ink = response > 16
    density = ink.mean(axis=1)
    rows = np.where(density > 0.008)[0]
    if len(rows) == 0:
        return []
    breaks = np.where(np.diff(rows) > 22)[0]
    starts = [int(rows[0])] + [int(rows[index + 1]) for index in breaks]
    ends = [int(rows[index]) for index in breaks] + [int(rows[-1])]
    panels: list[_Panel] = []
    for top, bottom in zip(starts, ends):
        if bottom - top < 50 or bottom - top > 1600:
            continue
        strip = ink[top:bottom]
        columns = np.where(strip.mean(axis=0) > 0.004)[0]
        if len(columns) < 80:
            continue
        left, right = int(columns[0]), int(columns[-1])
        if right - left < 180:
            continue
        pad_y, pad_x = 10, 8
        y0, y1 = max(0, top - pad_y), min(height, bottom + pad_y)
        x0, x1 = max(0, left - pad_x), min(width, right + pad_x)
        roi_gray = gray[y0:y1, x0:x1]
        blur = 15 if min(roi_gray.shape) >= 15 else 3
        if float(cv2.medianBlur(roi_gray, blur).std()) > 32:
            continue
        ink_ratio = float(ink[y0:y1, x0:x1].mean())
        if ink_ratio < 0.008 or ink_ratio > 0.35:
            continue
        panels.append(_Panel(x0, y0, x1 - x0, y1 - y0, image[y0:y1, x0:x1].copy(), "panel"))
        if len(panels) >= 10:
            break
    return panels


def _find_color_panels(image: np.ndarray) -> list[_Panel]:
    """Абзац на рівному кольоровому тлі: фіолетовий, коричневий, темний.

    Білий круг шукається окремо. Тут потрібні блоки, де літери світліші або темніші
    за однотонну заливку. Фотографія поруч має лишатися поза читанням.
    """
    height, width = image.shape[:2]
    longest = max(height, width)
    scale = 1500 / longest if longest > 1500 else 1.0
    small = (
        cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image
    )
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    saturation = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1]
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    response = cv2.max(
        cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel),
        cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel),
    )
    ink = (response > 16).astype(np.float32)
    blur = cv2.medianBlur(gray, 15).astype(np.float32)
    cell = 20
    rows = gray.shape[0] // cell
    cols = gray.shape[1] // cell
    if rows < 2 or cols < 2:
        return []
    trimmed_h, trimmed_w = rows * cell, cols * cell

    def blocked(values: np.ndarray) -> np.ndarray:
        view = values[:trimmed_h, :trimmed_w].reshape(rows, cell, cols, cell)
        return np.swapaxes(view, 1, 2)

    gray_cells = blocked(blur)
    ink_cells = blocked(ink)
    sat_cells = blocked(saturation.astype(np.float32))
    hit = (
        (ink_cells.mean(axis=(2, 3)) >= 0.18)
        & (gray_cells.std(axis=(2, 3)) <= 18)
        & (gray_cells.mean(axis=(2, 3)) >= 25)
        & (gray_cells.mean(axis=(2, 3)) <= 215)
        & (sat_cells.mean(axis=(2, 3)) <= 155)
    )
    mask = np.zeros((trimmed_h, trimmed_w), np.uint8)
    ys, xs = np.where(hit)
    for y, x in zip(ys, xs):
        mask[y * cell : (y + 1) * cell, x * cell : (x + 1) * cell] = 255
    if int(mask.sum()) == 0:
        return []
    joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((cell, cell), np.uint8))
    contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    page_area = float(height * width)
    candidates: list[tuple[int, _Panel]] = []
    for contour in contours:
        cells = int(cv2.contourArea(contour) / (cell * cell))
        if cells < 12:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if w * h > joined.shape[0] * joined.shape[1] * 0.22:
            continue
        x0 = max(0, int(x / scale) - 8)
        y0 = max(0, int(y / scale) - 8)
        x1 = min(width, int((x + w) / scale) + 8)
        y1 = min(height, int((y + h) / scale) + 8)
        if min(x1 - x0, y1 - y0) < 70 or (x1 - x0) * (y1 - y0) > page_area * 0.22:
            continue
        crop = image[y0:y1, x0:x1].copy()
        candidates.append((cells, _Panel(x0, y0, x1 - x0, y1 - y0, crop, "panel")))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [panel for _cells, panel in candidates[:8]]


def _overlap_fraction(box, other) -> float:
    """Частка площі box, яка вже лежить усередині other."""
    ax, ay, aw, ah = box
    bx, by, bw, bh = other
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    area = float(aw * ah)
    if area <= 0:
        return 0.0
    return ix * iy / area


def _dedupe_panels(panels: list[_Panel]) -> list[_Panel]:
    ordered = sorted(panels, key=lambda panel: panel.w * panel.h, reverse=True)
    kept: list[_Panel] = []
    for panel in ordered:
        box = (panel.x, panel.y, panel.w, panel.h)
        if any(_iou(box, (other.x, other.y, other.w, other.h)) > 0.55 for other in kept):
            continue
        kept.append(panel)
    return kept[:16]


def _clear_border(mask: np.ndarray) -> np.ndarray:
    ff = mask.copy()
    height, width = ff.shape
    step = max(4, min(height, width) // 200)

    def flood(sx: int, sy: int) -> None:
        if ff[sy, sx] == 0:
            return
        cv2.floodFill(ff, None, (sx, sy), 0)

    for x in range(0, width, step):
        flood(x, 0)
        flood(min(width - 1, x), height - 1)
    for y in range(0, height, step):
        flood(0, y)
        flood(width - 1, min(height - 1, y))
    return ff


def image_warnings(image: np.ndarray) -> list[str]:
    """Знімок, з якого дрібний текст читати ненадійно."""
    if image.size == 0:
        return []
    small, _scale = _downscale(image, 900)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    notes: list[str] = []
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if sharpness < 18:
        notes.append(
            "Макет сильно розмитий. Дрібні числа і жирне накреслення звіряйте очима: "
            "автоматичний висновок тут ненадійний."
        )
    elif sharpness < 40:
        notes.append("Макет м'який. Дрібний текст міг прочитатися з помилками — спірні рядки варто збільшити.")
    if float(gray.std()) < 18:
        notes.append("Слабкий контраст макета. Частина рядків могла не потрапити в читання.")
    return notes


def small_text_warning(blocks) -> str:
    """Дрібний текст має замало пікселів на літеру: OCR тут помиляється частіше, ніж друкар."""
    heights = sorted(
        word.bbox[3]
        for block in blocks
        if block.origin not in {"pdf-text"}
        for word in block.words
        if word.conf >= 60 and sum(ch.isalpha() for ch in word.text) >= 4
    )
    if len(heights) < 40:
        return ""
    # Нижня чверть — це склад і дрібний друк, заради яких перевірка і робиться.
    low = heights[len(heights) // 4]
    if low >= 16:
        return ""
    return (
        f"Дрібний текст на макеті має лише близько {low} пікселів у висоту рядка. "
        "Для надійного читання потрібно 20 і більше: попросіть у дизайнера PDF (тоді програма сама "
        "збільшить векторний текст) або JPG/PNG з роздільністю від 600 dpi. "
        "Ще можна виділити область зі складом кнопкою «Область»."
    )


def _as_sequence(value) -> list:
    if value is None:
        return []
    if isinstance(value, np.ndarray):
        if value.ndim == 0:
            return [value.item()]
        return list(value.reshape(-1)) if value.dtype != object else [item for item in value.tolist()]
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _expand_columns(panels: list[_Panel]) -> list[_Panel]:
    expanded: list[_Panel] = []
    for panel in panels:
        expanded.extend(_split_columns(panel))
    return _dedupe_panels(expanded) if expanded else panels


def _split_columns(panel: _Panel) -> list[_Panel]:
    """Широке поле з порожнім проміжком читається за колонками, а не впереміш."""
    if panel.w < 700 or panel.w < panel.h * 1.15:
        return [panel]
    gray = cv2.cvtColor(panel.image, cv2.COLOR_BGR2GRAY) if panel.image.ndim == 3 else panel.image
    density = (gray < 165).mean(axis=0).astype(np.float32)
    if float(density.mean()) < 0.008:
        return [panel]
    smooth = np.convolve(density, np.ones(31, dtype=np.float32) / 31.0, mode="same")
    left = int(panel.w * 0.28)
    right = int(panel.w * 0.72)
    if right - left < 40:
        return [panel]
    valley = left + int(np.argmin(smooth[left:right]))
    if float(smooth[valley]) > 0.012:
        return [panel]
    lo = hi = valley
    while lo > left and float(smooth[lo]) < 0.015:
        lo -= 1
    while hi < right - 1 and float(smooth[hi]) < 0.015:
        hi += 1
    if hi - lo < 22:
        return [panel]
    parts: list[_Panel] = []
    for x0, x1 in ((0, lo), (hi, panel.w)):
        if x1 - x0 < 160:
            return [panel]
        crop = panel.image[:, x0:x1]
        parts.append(_Panel(panel.x + x0, panel.y, x1 - x0, panel.h, crop.copy(), panel.origin))
    return parts


def _deskew(image: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    """Легкий нахил рядка. Прямий макет не крутимо."""
    angle = _skew_angle(image)
    if abs(angle) < 0.35:
        return image, None
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    rotated = cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderValue=(255, 255, 255),
    )
    return rotated, cv2.invertAffineTransform(matrix)


# У скільки разів рядки мають бути рівнішими під широким кутом (до 20°), ніж у звичному
# діапазоні ±8°, щоб поле повернулось на цей кут. Підібрано на Екземпляри/: менше — узори
# під кутом починають повертати поля (Utv_BiskvitMalina −6%).
_WIDE_SKEW_GAIN = 1.6


def _skew_angle(image: np.ndarray) -> float:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    height, width = gray.shape[:2]
    if min(height, width) < 70 or max(height, width) < 140:
        return 0.0
    longest = max(height, width)
    if longest > 720:
        scale = 720 / longest
        gray = cv2.resize(
            gray,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    if float(np.median(gray)) < 110:
        # Світлий напис на темному полі (склад на коричневому колі друкарського аркуша):
        # рядки — світлі смуги, тож для профілю беремо негатив.
        gray = 255 - gray
    best_angle = 0.0
    best_score = -1.0
    for angle in np.linspace(-8.0, 8.0, 17):
        score = _projection_score(gray, float(angle))
        if score > best_score:
            best_score = score
            best_angle = float(angle)
    # Етикетки на друкарському аркуші часто стоять під 10–20°. Ширший пошук лише тоді,
    # коли нахил уперся в край звичайного діапазону.
    if abs(best_angle) >= 7.0:
        narrow_score = best_score
        wide_angle, wide_score = best_angle, best_score
        for angle in np.linspace(-20.0, 20.0, 41):
            score = _projection_score(gray, float(angle))
            if score > wide_score:
                wide_score = score
                wide_angle = float(angle)
        # Ширший кут — лише коли рядки за ним явно рівніші: узор чи фото під кутом
        # дають слабкий пік і не повинні повертати поле.
        if abs(wide_angle) > 8.5 and wide_score >= narrow_score * _WIDE_SKEW_GAIN:
            best_angle, best_score = wide_angle, wide_score
    refined = best_angle
    if abs(best_angle) >= 0.4:
        for angle in np.linspace(best_angle - 0.8, best_angle + 0.8, 9):
            score = _projection_score(gray, float(angle))
            if score > best_score:
                best_score = score
                refined = float(angle)
    if abs(refined) < 0.35 or abs(refined) > 20.5:
        return 0.0
    return refined


def _projection_score(gray: np.ndarray, angle: float) -> float:
    if abs(angle) < 0.05:
        rotated = gray
    else:
        height, width = gray.shape[:2]
        matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
        rotated = cv2.warpAffine(gray, matrix, (width, height), flags=cv2.INTER_LINEAR, borderValue=255)
    projection = (rotated < 160).sum(axis=1).astype(np.float32)
    return float(projection.var())


def _unmap_affine(box, inverse) -> tuple[float, float, float, float]:
    x, y, w, h = box
    corners = np.array([[x, y], [x + w, y], [x, y + h], [x + w, y + h]], dtype=np.float32).reshape(-1, 1, 2)
    mapped = cv2.transform(corners, inverse).reshape(-1, 2)
    xs = mapped[:, 0]
    ys = mapped[:, 1]
    return (float(xs.min()), float(ys.min()), float(xs.max() - xs.min()), float(ys.max() - ys.min()))


def _add_missing_words(primary: list[OcrWord], secondary: list[OcrWord]) -> list[OcrWord]:
    """Друге читання лише дописує слова, яких іще немає. Уже прочитане не замінює."""
    merged = list(primary)
    for word in secondary:
        if any(_iou(word.bbox, other.bbox) > 0.4 for other in merged):
            continue
        merged.append(word)
    return merged


def _read_gap_lines(panel, existing: list[OcrWord], languages, tess, data_dir, block_id: int, budget: list[int]):
    """Рядок, який читання всього поля пропустило."""
    found: list[OcrWord] = []
    if budget[0] <= 0 or panel.h < 50:
        return found
    gray = cv2.cvtColor(panel.image, cv2.COLOR_BGR2GRAY) if panel.image.ndim == 3 else panel.image
    ink = gray < 165
    rows = np.where(ink.mean(axis=1) > 0.012)[0]
    if len(rows) == 0:
        return found
    breaks = np.where(np.diff(rows) > 3)[0]
    starts = [int(rows[0])] + [int(rows[index + 1]) for index in breaks]
    ends = [int(rows[index]) for index in breaks] + [int(rows[-1])]
    for top, bottom in zip(starts, ends):
        if budget[0] <= 0:
            break
        if bottom - top < 12 or bottom - top > 72:
            continue
        abs_top = panel.y + top
        abs_bottom = panel.y + bottom
        if any(abs_top - 3 <= word.bbox[1] + word.bbox[3] / 2 <= abs_bottom + 3 for word in existing):
            continue
        columns = np.where(ink[top:bottom].mean(axis=0) > 0.02)[0]
        if len(columns) < 20:
            continue
        x0, x1 = int(columns[0]), int(columns[-1]) + 1
        if x1 - x0 < 40:
            continue
        crop = panel.image[max(0, top - 2) : min(panel.h, bottom + 3), max(0, x0 - 4) : min(panel.w, x1 + 4)]
        if crop.size == 0:
            continue
        prepared, stroke_gray, scale = _prepare_for_reading(crop, target_width=2200, max_scale=4.0)
        raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=7)
        local = _Panel(
            panel.x + max(0, x0 - 4),
            panel.y + max(0, top - 2),
            crop.shape[1],
            crop.shape[0],
            crop,
            panel.origin,
        )
        words = _words_from_tsv(
            raw,
            prepared,
            scale,
            0,
            local,
            block_id,
            measure=True,
            stroke_gray=stroke_gray,
        )
        if not words:
            continue
        budget[0] -= 1
        found.extend(words)
    return found


def _read_panel(panel, languages, search_rotations, tess, data_dir, block_id: int) -> list[OcrWord]:
    angles = (0, 2, 1, 3) if search_rotations else (0,)
    deskewed, undo = _deskew(panel.image)
    frame = (deskewed.shape[1], deskewed.shape[0])
    best_words: list[OcrWord] = []
    best_score = -1.0
    best_k = 0
    best_pack = None
    for k in angles:
        rotated = _rotate_cw(deskewed, k)
        prepared, stroke_gray, scale = _prepare_for_reading(rotated)
        raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=6)
        if len(raw) < 8:
            alt = _tesseract_tsv(prepared, languages, tess, data_dir, psm=4)
            if _reading_score(alt) > _reading_score(raw):
                raw = alt
        words = _words_from_tsv(
            raw,
            prepared,
            scale,
            k,
            panel,
            block_id,
            measure=True,
            stroke_gray=stroke_gray,
            frame_size=frame,
            undo_affine=undo,
        )
        score = _reading_score(words)
        if score > best_score:
            best_score = score
            best_words = words
            best_k = k
            best_pack = (prepared, stroke_gray, scale, k)
        # Боковий текст на крузі дає сотні сміттєвих слів і кілька десятків
        # випадкових кириличних. Такий кут не приймаємо за готове читання.
        if _reading_is_clear(words):
            break
    confident = _reading_is_clear(best_words)
    if best_pack is not None and not confident and best_words:
        rotated = _rotate_cw(_boost_contrast(deskewed), best_k)
        prepared, stroke_gray, scale = _prepare_for_reading(rotated)
        raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=6)
        words = _words_from_tsv(
            raw,
            prepared,
            scale,
            best_k,
            panel,
            block_id,
            measure=True,
            stroke_gray=stroke_gray,
            frame_size=frame,
            undo_affine=undo,
        )
        score = _reading_score(words)
        if score > best_score * 1.08 and len(words) >= max(4, int(len(best_words) * 0.8)):
            best_score = score
            best_words = words
            best_pack = (prepared, stroke_gray, scale, best_k)
    if best_pack is not None and not confident:
        prepared, stroke_gray, scale, k = best_pack
        alt = _tesseract_tsv(prepared, languages, tess, data_dir, psm=4)
        alt_words = _words_from_tsv(
            alt,
            prepared,
            scale,
            k,
            panel,
            block_id,
            measure=True,
            stroke_gray=stroke_gray,
            frame_size=frame,
            undo_affine=undo,
        )
        best_words = _add_missing_words(best_words, alt_words)
    median_gray = float(np.median(cv2.cvtColor(deskewed, cv2.COLOR_BGR2GRAY)))
    if best_pack is not None and _needs_light_ink(best_words, median_gray):
        lifted = _rotate_cw(_lift_light_ink(deskewed), best_k)
        prepared, stroke_gray, scale = _prepare_for_reading(lifted)
        raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=6)
        words = _words_from_tsv(
            raw,
            prepared,
            scale,
            best_k,
            panel,
            block_id,
            measure=True,
            stroke_gray=stroke_gray,
            frame_size=frame,
            undo_affine=undo,
        )
        if _light_reading_wins(best_words, best_score, words):
            best_words = words
    if best_k and best_words:
        best_words = _add_missing_words(
            best_words,
            _read_turned_line_gaps(
                deskewed, undo, best_k, panel, best_words, languages, tess, data_dir, block_id
            ),
        )
    if best_k:
        log.info("Поле %s краще читається з поворотом %s°", block_id, best_k * 90)
    table_words = _read_table(panel, languages, tess, data_dir, block_id, best_words)
    return _dedupe(best_words + table_words)


def _address_head_words(panel, languages, tess, data_dir, block_id: int) -> list[OcrWord]:
    """Верх адресного блоку без плашки «Вжити до»: там індекс і вулиця читаються цілком."""
    if panel.h > 220 or panel.h < 80 or panel.w < 700:
        return []
    height, width = panel.image.shape[:2]
    top, bottom = 0, int(height * 0.416)
    right = int(width * 0.498)
    if bottom - top < 24 or right < 80:
        return []
    crop = panel.image[top:bottom, :right]
    scale = 2.2
    prepared = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=6)
    local = _Panel(panel.x, panel.y + top, crop.shape[1], crop.shape[0], crop, panel.origin)
    words = _words_from_tsv(raw, prepared, scale, 0, local, block_id, measure=False)
    return _join_split_digits(words)


def _join_split_digits(words: list[OcrWord]) -> list[OcrWord]:
    """«4903» і «3» впритул — це індекс 49033, а не два числа."""
    if not words:
        return []
    joined: list[OcrWord] = [words[0]]
    for word in words[1:]:
        prev = joined[-1]
        gap = word.bbox[0] - (prev.bbox[0] + prev.bbox[2])
        close = 0 <= gap <= max(8, int(prev.bbox[3] * 0.45))
        if close and prev.text.isdigit() and word.text.rstrip(",.").isdigit() and len(word.text.rstrip(",.")) <= 2:
            prev.text = prev.text + word.text
            prev.norm = normalize_token(prev.text)
            x2 = max(prev.bbox[0] + prev.bbox[2], word.bbox[0] + word.bbox[2])
            y1 = min(prev.bbox[1], word.bbox[1])
            y2 = max(prev.bbox[1] + prev.bbox[3], word.bbox[1] + word.bbox[3])
            prev.bbox = (prev.bbox[0], y1, x2 - prev.bbox[0], y2 - y1)
            continue
        joined.append(word)
    return joined


def _read_table(panel, languages, tess, data_dir, block_id: int, existing: list[OcrWord]) -> list[OcrWord]:
    gray = cv2.cvtColor(panel.image, cv2.COLOR_BGR2GRAY)
    inv = cv2.threshold(gray, 180, 255, cv2.THRESH_BINARY_INV)[1]
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(24, panel.w // 18), 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(24, panel.h // 30)))
    horizontal = cv2.morphologyEx(inv, cv2.MORPH_OPEN, h_kernel)
    vertical = cv2.morphologyEx(inv, cv2.MORPH_OPEN, v_kernel)
    if int(horizontal.sum()) < 8000 or int(vertical.sum()) < 8000:
        return []
    grid = cv2.dilate(cv2.bitwise_or(horizontal, vertical), np.ones((3, 3), np.uint8))
    cells_mask = cv2.bitwise_not(grid)
    contours, _ = cv2.findContours(cells_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[:2]
    # findContours always returns 2 values; the slice keeps the type checker calm.
    words: list[OcrWord] = []
    cell_index = 0
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w < 28 or h < 16 or w > panel.w * 0.8 or h > panel.h * 0.45:
            continue
        if cv2.contourArea(contour) < 400:
            continue
        crop = panel.image[y : y + h, x : x + w]
        prepared, stroke_gray, scale = _prepare_for_reading(crop, target_width=640, max_scale=3.0)
        raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=7)
        local_panel = _Panel(panel.x + x, panel.y + y, w, h, crop, "cell")
        cell_words = _words_from_tsv(
            raw,
            prepared,
            scale,
            0,
            local_panel,
            block_id,
            measure=True,
            stroke_gray=stroke_gray,
        )
        for word in cell_words:
            word.line_id = f"p{block_id}-cell{cell_index}-{word.line_id}"
            if any(_iou(word.bbox, other.bbox) > 0.45 for other in existing):
                continue
            words.append(word)
        cell_index += 1
        if cell_index > 60:
            break
    return words


def _sparse_pass(image, panels, languages, search_rotations, tess, data_dir, block_id: int) -> list[OcrWord]:
    small, scale = _downscale(image, 2200)
    angles = (0, 1, 2, 3) if search_rotations else (0,)
    found: list[OcrWord] = []
    for k in angles:
        rotated = _rotate_cw(small, k)
        raw = _tesseract_tsv(rotated, languages, tess, data_dir, psm=11)
        for row in raw:
            if row["conf"] < 60 or not meaningful_text(row["text"]):
                continue
            if _cyr_count(row["text"]) + sum(ch.isdigit() for ch in row["text"]) < 2 and len(row["text"]) < 4:
                continue
            box = _scale_box(row["box"], 1.0 / scale)
            box = _map_box_from_rotation(box, k, small.shape[1], small.shape[0])
            cx = box[0] + box[2] / 2
            cy = box[1] + box[3] / 2
            if any(panel.contains(cx, cy) and panel.w * panel.h > 20_000 for panel in panels):
                continue
            norm = normalize_token(row["text"])
            if not norm:
                continue
            found.append(
                OcrWord(
                    text=row["text"],
                    norm=norm,
                    conf=row["conf"],
                    bbox=_clip_box(box, image.shape[1], image.shape[0]),
                    block_id=block_id,
                    line_id=f"sparse-{k}-{row['line']}",
                    stroke=None,
                )
            )
    return _dedupe(found)


def _boost_contrast(image: np.ndarray) -> np.ndarray:
    """Підсилює блідий дрібний текст перед повторним читанням слабкого поля."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def _lift_light_ink(image: np.ndarray) -> np.ndarray:
    """Світлі літери на кольоровій заливці стають темними на білому."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    light = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)
    norm = cv2.normalize(light, None, 0, 255, cv2.NORM_MINMAX)
    return cv2.cvtColor(255 - norm, cv2.COLOR_GRAY2BGR)


def _needs_light_ink(words, median_gray: float) -> bool:
    """Освітлювати фон лише коли поле кольорове і поточне читання ще мутне."""
    if median_gray >= 230 or _reading_is_clear(words):
        return False
    return _reading_score(words) >= 800


def _cyrillic_stats(words) -> tuple[int, float]:
    cyrillic = [word for word in words if _cyr_count(word.text) >= 3]
    if not cyrillic:
        return 0, 0.0
    return len(cyrillic), sum(word.conf for word in cyrillic) / len(cyrillic)


def _light_reading_wins(previous, previous_score: float, candidate) -> bool:
    score = _reading_score(candidate)
    if previous_score <= 0 or score < previous_score * 1.12:
        return False
    old_count, old_mean = _cyrillic_stats(previous)
    new_count, new_mean = _cyrillic_stats(candidate)
    if new_count < max(4, int(old_count * 0.85)):
        return False
    return new_mean + 1 >= old_mean


def _line_worth_keeping(words: list[OcrWord]) -> bool:
    """Рядок з пропуску лишаємо, якщо в ньому є слово або дріб, а не шум лінійки."""
    for word in words:
        if _cyr_count(word.text) >= 3 and word.conf >= 60:
            return True
        if word.conf >= 70 and re.fullmatch(r"\d{1,4}[,.]\d{1,2}", word.text.strip()):
            return True
    return False


def _read_turned_line_gaps(deskewed, undo, turns, panel, existing, languages, tess, data_dir, block_id: int):
    """Рядки, які читання всього поля пропустило вже на виграшному повороті."""
    found: list[OcrWord] = []
    rotated = _rotate_cw(deskewed, turns)
    if min(rotated.shape[:2]) < 40:
        return found
    gray = cv2.cvtColor(rotated, cv2.COLOR_BGR2GRAY) if rotated.ndim == 3 else rotated
    ink = gray < 165
    rows = np.where(ink.mean(axis=1) > 0.012)[0]
    if len(rows) == 0:
        return found
    breaks = np.where(np.diff(rows) > 3)[0]
    starts = [int(rows[0])] + [int(rows[index + 1]) for index in breaks]
    ends = [int(rows[index]) for index in breaks] + [int(rows[-1])]
    pre_w, pre_h = deskewed.shape[1], deskewed.shape[0]
    budget = 6
    for top, bottom in zip(starts, ends):
        if budget <= 0:
            break
        if bottom - top < 10 or bottom - top > 72:
            continue
        columns = np.where(ink[top:bottom].mean(axis=0) > 0.02)[0]
        if len(columns) < 20:
            continue
        x0, x1 = int(columns[0]), int(columns[-1]) + 1
        if x1 - x0 < 40:
            continue
        local = _map_box_from_rotation((x0, top, x1 - x0, bottom - top), turns, pre_w, pre_h)
        if undo is not None:
            local = _unmap_affine(local, undo)
        absolute = (
            panel.x + local[0],
            panel.y + local[1],
            local[2],
            local[3],
        )
        if any(_center_inside(word.bbox, absolute) for word in existing):
            continue
        crop_x = max(0, x0 - 4)
        crop_y = max(0, top - 2)
        crop = rotated[crop_y : min(rotated.shape[0], bottom + 3), crop_x : min(rotated.shape[1], x1 + 4)]
        if crop.size == 0:
            continue
        prepared, stroke_gray, scale = _prepare_for_reading(crop, target_width=2200, max_scale=4.0)
        raw = _tesseract_tsv(prepared, languages, tess, data_dir, psm=7)
        local_panel = _Panel(0, 0, crop.shape[1], crop.shape[0], crop, panel.origin)
        words = _words_from_tsv(
            raw,
            prepared,
            scale,
            0,
            local_panel,
            block_id,
            measure=False,
        )
        for word in words:
            rotated_box = (crop_x + word.bbox[0], crop_y + word.bbox[1], word.bbox[2], word.bbox[3])
            mapped = _map_box_from_rotation(rotated_box, turns, pre_w, pre_h)
            if undo is not None:
                mapped = _unmap_affine(mapped, undo)
            word.bbox = _clip_box(
                (panel.x + mapped[0], panel.y + mapped[1], mapped[2], mapped[3]),
                panel.x + panel.w,
                panel.y + panel.h,
            )
        if not _line_worth_keeping(words):
            continue
        budget -= 1
        found.extend(words)
    return found


def _center_inside(bbox, box) -> bool:
    x, y, w, h = bbox
    cx, cy = x + w / 2, y + h / 2
    bx, by, bw, bh = box
    return bx <= cx <= bx + bw and by <= cy <= by + bh


def _is_latin_slip(text: str) -> bool:
    """Коротке латинське слово поруч із кирилицею. Цифри і назви з 4 літер не чіпаємо."""
    letters = [ch for ch in text if ch.isalpha()]
    if not 2 <= len(letters) <= 4:
        return False
    if len(letters) == 4 and all(ch.isupper() for ch in letters):
        # BOSS, HYPE, DOOM — назви бренду великими латинськими літерами.
        return False
    if any(ch.isdigit() for ch in text):
        return False
    return all(ch.isascii() and ch.isalpha() for ch in letters)


def _cyrillic_piece(text: str) -> str:
    pieces = re.findall(r"[А-Яа-яІіЇїЄєҐґ]{2,8}", text)
    if not pieces:
        return ""
    return max(pieces, key=len)


def _agreed_cyrillic(first: str, second: str, letter_count: int) -> str:
    """Два незалежні читання збіглися в кирилічне слово тієї ж довжини. Інакше порожньо."""
    left, right = _cyrillic_piece(first), _cyrillic_piece(second)
    if not left or left.casefold() != right.casefold():
        return ""
    if len(left) != letter_count or any(ch.isdigit() for ch in left):
        return ""
    return left


def _repair_latin_slips(image, blocks, languages: str, tess: str, data_dir: str) -> None:
    """Перечитує коротке латинське слово лише кирилицею. Еталон сюди не передається."""
    cyrillic = "+".join(part for part in languages.split("+") if part and part != "eng") or "ukr"
    budget = 40
    for block in blocks:
        by_line: dict[str, list[OcrWord]] = {}
        for word in block.words:
            by_line.setdefault(word.line_id, []).append(word)
        for word in block.words:
            if budget <= 0:
                return
            # «ANA» замість «для», «WO» замість «що» Tesseract видає і з високою впевненістю.
            if word.conf >= 96 or not _is_latin_slip(word.text):
                continue
            neighbors = [item for item in by_line.get(word.line_id, []) if item is not word]
            if not any(_cyr_count(item.text) >= 3 for item in neighbors):
                continue
            if any(any(ch.isdigit() for ch in item.text) for item in neighbors):
                continue
            agreed = _reread_slip(image, word.bbox, cyrillic, tess, data_dir, sum(ch.isalpha() for ch in word.text))
            budget -= 1
            if not agreed:
                continue
            word.text = agreed
            word.norm = normalize_token(agreed)
            word.conf = max(word.conf, 80.0)


def _reread_slip(image, bbox, languages: str, tess: str, data_dir: str, letter_count: int) -> str:
    height, width = image.shape[:2]
    x, y, w, h = bbox
    pad_x, pad_y = max(4, int(w * 0.08)), max(3, int(h * 0.25))
    x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
    x1, y1 = min(width, x + w + pad_x), min(height, y + h + pad_y)
    if x1 - x0 < 6 or y1 - y0 < 6:
        return ""
    crop = image[y0:y1, x0:x1]
    scale = max(2.0, min(6.0, 90.0 / max(crop.shape[0], 1)))
    big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    readings: list[str] = []
    for candidate in (big, cv2.cvtColor(otsu, cv2.COLOR_GRAY2BGR)):
        padded = cv2.copyMakeBorder(candidate, 16, 16, 16, 16, cv2.BORDER_REPLICATE)
        rows = _tesseract_tsv(padded, languages, tess, data_dir, psm=7)
        readings.append(" ".join(row["text"] for row in rows if row["conf"] >= 30))
        if len(readings) == 2:
            break
    if len(readings) < 2:
        return ""
    return _agreed_cyrillic(readings[0], readings[1], letter_count)


# Найбільше поле для Tesseract, пікселів; 0 — без межі. На сервері з 2 ГБ задається LABEL_AUDIT_PANEL_MAX_MEGAPIXELS.
_PANEL_MAX_PIXELS = float(os.environ.get("LABEL_AUDIT_PANEL_MAX_MEGAPIXELS", "") or 0) * 1e6


def _prepare_for_reading(image: np.ndarray, target_width: int = 3200, max_scale: float = 4.0):
    height, width = image.shape[:2]
    scale = 1.0
    if width < target_width:
        scale = min(max_scale, target_width / max(width, 1))
    if height * scale > 4200:
        scale = min(scale, 4200 / max(height, 1))
    scale = max(1.0, scale)
    if _PANEL_MAX_PIXELS and height * width * scale * scale > _PANEL_MAX_PIXELS:
        # сервер з малою пам'яттю: Tesseract на полі в 10+ Мп бере сотні МБ, читаємо зменшену копію
        scale = (_PANEL_MAX_PIXELS / float(height * width)) ** 0.5
    if scale > 1.01:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    elif scale < 0.99:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    blur = cv2.GaussianBlur(image, (0, 0), 1.1)
    sharp = cv2.addWeighted(image, 1.45, blur, -0.45, 0)
    return sharp, gray, scale


def _line_bands(raw: list[dict], height: int) -> dict[str, tuple[int, int]]:
    """Спільна вертикаль рядка: рамка Tesseract часто зрізає верх жирної літери."""
    grouped: dict[str, list[tuple[int, int]]] = {}
    for row in raw:
        x, y, w, h = row["box"]
        if h < 6:
            continue
        grouped.setdefault(row["line"], []).append((y, y + h))
    bands = {}
    for line, spans in grouped.items():
        top = sorted(item[0] for item in spans)[len(spans) // 2]
        bottom = sorted(item[1] for item in spans)[len(spans) // 2]
        pad = max(1, int((bottom - top) * 0.18))
        bands[line] = (max(0, top - pad), min(height, bottom + pad))
    return bands


def _snap_to_band(box, band) -> tuple[int, int, int, int]:
    x, y, w, h = box
    if not band or w <= 0:
        return box
    top, bottom = band
    if bottom - top < 8:
        return box
    return (x, top, w, bottom - top)


def _words_from_tsv(
    raw,
    prepared,
    scale,
    k,
    panel,
    block_id: int,
    measure: bool,
    stroke_gray=None,
    frame_size: tuple[int, int] | None = None,
    undo_affine=None,
) -> list[OcrWord]:
    if stroke_gray is not None:
        gray = stroke_gray
    else:
        gray = cv2.cvtColor(prepared, cv2.COLOR_BGR2GRAY) if prepared.ndim == 3 else prepared
    if frame_size is None:
        pre_w, pre_h = panel.image.shape[1], panel.image.shape[0]
    else:
        pre_w, pre_h = frame_size
    bands = _line_bands(raw, prepared.shape[0])
    words: list[OcrWord] = []
    for row in raw:
        if row["conf"] < 35 or not meaningful_text(row["text"]):
            continue
        norm = normalize_token(row["text"])
        if not norm:
            continue
        up_box = _snap_to_band(row["box"], bands.get(row["line"]))
        stroke = measure_stroke(gray, up_box) if measure else None
        if stroke is not None and scale > 0:
            stroke = stroke / scale
        weight = None
        if measure:
            x, y, w, h = row["box"]
            pad_y = max(1, int(round(h * 0.25)))
            weight = measure_weight(gray, (x, y - pad_y, w, h + pad_y * 2))
        local = _scale_box(up_box, 1.0 / scale)
        local = _map_box_from_rotation(local, k, pre_w, pre_h)
        if undo_affine is not None:
            local = _unmap_affine(local, undo_affine)
        absolute = (
            int(round(panel.x + local[0])),
            int(round(panel.y + local[1])),
            int(round(local[2])),
            int(round(local[3])),
        )
        words.append(
            OcrWord(
                text=row["text"],
                norm=norm,
                conf=row["conf"],
                bbox=absolute,
                block_id=block_id,
                line_id=f"p{block_id}-k{k}-l{row['line']}",
                stroke=stroke,
                weight=weight,
            )
        )
    return words


def _reading_is_clear(words) -> bool:
    """Довгий текст, у якому більшість слів — упевнена кирилиця.

    Поворот на бік дає багато слів, але кирилиця серед них рідкісна і невпевнена.
    """
    if len(words) < 40:
        return False
    cyrillic = [word for word in words if _cyr_count(word.text) >= 3]
    if len(cyrillic) < 25 or len(cyrillic) < 0.45 * len(words):
        return False
    mean_conf = sum(word.conf for word in cyrillic) / len(cyrillic)
    return mean_conf >= 78


def _reading_score(words) -> float:
    total = 0.0
    for word in words:
        text = word.text if isinstance(word, OcrWord) else word["text"]
        conf = word.conf if isinstance(word, OcrWord) else word["conf"]
        weight = _cyr_count(text) + 0.3 * sum(ch.isdigit() for ch in text)
        if weight <= 0:
            continue
        total += conf * min(weight, 12)
    return total


def _cyr_count(text: str) -> int:
    return sum(1 for ch in text if "\u0400" <= ch <= "\u04ff" or ch in "ІіЇїЄєҐґ")


# Скільки разів Tesseract не відповів під час поточного читання (таймаут, сон комп’ютера, збій).
# Таке читання неповне: його не можна класти в пам’ять файлу.
_FAILURES = [0]


def reading_failures() -> int:
    return _FAILURES[0]


def _tesseract_tsv(image: np.ndarray, languages: str, tess: str, data_dir: str, psm: int) -> list[dict]:
    from label_audit.tess_runtime import read_tsv

    remembered = read_tsv(image, languages, data_dir, psm)
    if remembered is not None:
        return remembered
    fd, png_path = tempfile.mkstemp(suffix=".png", dir=_tess_temp())
    os.close(fd)
    out_base = png_path[:-4]
    try:
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            return []
        encoded.tofile(png_path)
        command = [
            tess,
            png_path,
            out_base,
            "-l",
            languages,
            "--tessdata-dir",
            data_dir,
            "--oem",
            "1",
            "--psm",
            str(psm),
            "-c",
            "preserve_interword_spaces=1",
            "tsv",
        ]
        completed = run_hidden(command, 180)
        tsv_path = out_base + ".tsv"
        if not os.path.isfile(tsv_path):
            err = completed.stderr.decode("utf-8", errors="replace")[:400]
            log.warning("Tesseract не повернув TSV (psm %s): %s", psm, err)
            _FAILURES[0] += 1
            return []
        return _parse_tsv(tsv_path)
    except subprocess.TimeoutExpired:
        log.warning("Tesseract перевищив час очікування (psm %s)", psm)
        _FAILURES[0] += 1
        return []
    except OSError as exc:
        log.warning("Tesseract не запустився (psm %s): %s", psm, exc)
        _FAILURES[0] += 1
        return []
    finally:
        for path in (png_path, out_base + ".tsv"):
            try:
                os.remove(path)
            except OSError:
                pass


def _parse_tsv(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = handle.read().splitlines()
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < 12 or parts[0] != "5":
            continue
        text = parts[11].strip()
        if not text:
            continue
        try:
            conf = float(parts[10])
        except ValueError:
            continue
        if conf < 0:
            continue
        left, top, width, height = (int(float(parts[i])) for i in range(6, 10))
        rows.append(
            {
                "text": text,
                "conf": conf,
                "box": (left, top, width, height),
                "line": f"{parts[2]}-{parts[4]}",
            }
        )
    return rows


def reread_phrase(image: np.ndarray, bbox: tuple[int, int, int, int], languages: str) -> list[tuple[str, float]]:
    """Кілька незалежних читань одного фрагмента."""
    height, width = image.shape[:2]
    x, y, w, h = bbox
    pad_x = max(8, int(w * 0.08))
    pad_y = max(6, int(h * 0.35))
    x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
    x1, y1 = min(width, x + w + pad_x), min(height, y + h + pad_y)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return []
    crop = image[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    variants = [crop]
    up_h = gray.shape[0]
    scale = 1.0 if up_h >= 90 else min(3.0, 96 / max(up_h, 1))
    if scale > 1.01:
        variants = [cv2.resize(item, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) for item in (crop,)]
        gray = cv2.cvtColor(variants[0], cv2.COLOR_BGR2GRAY)
    else:
        gray = cv2.cvtColor(variants[0], cv2.COLOR_BGR2GRAY)
    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    images = [variants[0], cv2.cvtColor(otsu, cv2.COLOR_GRAY2BGR)]
    try:
        tess = find_tesseract()
        data_dir = tessdata_dir()
    except OcrError:
        return []
    readings: list[tuple[str, float]] = []
    for candidate in images:
        rows = _tesseract_tsv(candidate, languages, tess, data_dir, psm=7)
        if not rows:
            continue
        text = " ".join(row["text"] for row in rows)
        conf = sum(row["conf"] for row in rows) / len(rows)
        readings.append((text, conf))
    return readings


_REREAD_MAX_PIXELS = 3_000_000


def reread_word(image: np.ndarray, bbox: tuple[int, int, int, int], languages: str, digits: bool = False):
    """Незалежні читання одного слова: інший кегль, інша бінаризація, інший набір мов.

    Генератор: той, хто викликає, зупиняється, коли голосів досить. Це друга перевірка
    спірного слова. Еталон сюди не передається.
    """
    height, width = image.shape[:2]
    x, y, w, h = bbox
    pad_x = max(5, int(w * 0.06))
    pad_y = max(4, int(h * 0.30))
    x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
    x1, y1 = min(width, x + w + pad_x), min(height, y + h + pad_y)
    if x1 - x0 < 6 or y1 - y0 < 6:
        return
    crop = image[y0:y1, x0:x1]
    try:
        tess = find_tesseract()
        data_dir = tessdata_dir()
    except OcrError:
        return
    # Велике слово (заголовок, рядок таблиці), збільшене в 3–8 разів, — десятки мегапікселів і сотні МБ у
    # Tesseract. Межа збільшеної копії: розпізнаванню цього досить, а пам'ять сервера (512 МБ) ціла.
    most = (_REREAD_MAX_PIXELS / float(max(1, crop.shape[0] * crop.shape[1]))) ** 0.5
    if digits:
        # Спірне число: спершу прочитання лише цифрами — мовна модель плутає «3» і «5».
        gray_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        _, otsu_crop = cv2.threshold(gray_crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        for candidate, target in ((gray_crop, 4.0), (otsu_crop, 6.0), (gray_crop, 8.0)):
            scale = min(8.0, most, max(1.0, target * 40.0 / max(crop.shape[0], 1)))
            padded = cv2.copyMakeBorder(candidate, 8, 8, 8, 8, cv2.BORDER_REPLICATE)
            text = _tesseract_text(padded, tess, data_dir, psm=7, scale=scale, whitelist=_NUMBER_CHARS)
            if text:
                yield text
    cyrillic_only = "+".join(part for part in languages.split("+") if part != "eng") or languages
    sets = [languages] if cyrillic_only == languages else [cyrillic_only, languages]
    for target in (3.2, 4.6):
        scale = max(1.0, target * 40.0 / max(crop.shape[0], 1)) if crop.shape[0] < 40 else target
        scale = min(scale, 8.0, max(1.0, most))
        big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
        _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        for candidate in (big, cv2.cvtColor(otsu, cv2.COLOR_GRAY2BGR)):
            padded = cv2.copyMakeBorder(candidate, 24, 24, 24, 24, cv2.BORDER_REPLICATE)
            for language in sets:
                for psm in (7, 8):
                    rows = _tesseract_tsv(padded, language, tess, data_dir, psm=psm)
                    text = " ".join(row["text"] for row in rows if row["conf"] >= 30).strip()
                    if text:
                        yield text


def _rotate_cw(image: np.ndarray, k: int) -> np.ndarray:
    if k % 4 == 0:
        return image
    code = {
        1: cv2.ROTATE_90_CLOCKWISE,
        2: cv2.ROTATE_180,
        3: cv2.ROTATE_90_COUNTERCLOCKWISE,
    }[k % 4]
    return cv2.rotate(image, code)


def inv_rotate_point(x: float, y: float, k: int, width: int, height: int) -> tuple[float, float]:
    """Точка із зображення, поверненого на k*90° за годинниковою, у вихідні координати.

    width і height — розміри ДО повороту.
    """
    k = k % 4
    if k == 0:
        return x, y
    if k == 1:
        return y, height - 1 - x
    if k == 2:
        return width - 1 - x, height - 1 - y
    return width - 1 - y, x


def _map_box_from_rotation(box, k: int, width: int, height: int):
    x, y, w, h = box
    corners = [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
    mapped = [inv_rotate_point(px, py, k, width, height) for px, py in corners]
    xs = [p[0] for p in mapped]
    ys = [p[1] for p in mapped]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _scale_box(box, factor: float):
    x, y, w, h = box
    return (x * factor, y * factor, w * factor, h * factor)


def _clip_box(box, width: int, height: int) -> tuple[int, int, int, int]:
    x, y, w, h = box
    x1 = max(0, int(round(x)))
    y1 = max(0, int(round(y)))
    x2 = min(width, int(round(x + w)))
    y2 = min(height, int(round(y + h)))
    return (x1, y1, max(1, x2 - x1), max(1, y2 - y1))


def _downscale(image: np.ndarray, max_side: int) -> tuple[np.ndarray, float]:
    height, width = image.shape[:2]
    longest = max(height, width)
    if longest <= max_side:
        return image, 1.0
    scale = max_side / longest
    resized = cv2.resize(
        image,
        (max(1, int(width * scale)), max(1, int(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    return resized, scale


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union if union else 0.0


def _dedupe(words: list[OcrWord]) -> list[OcrWord]:
    """Прибирає повторні рамки, не ламаючи порядку читання Tesseract."""
    ranks = {id(word): index for index, word in enumerate(words)}
    by_confidence = sorted(words, key=lambda word: word.conf, reverse=True)
    kept: list[OcrWord] = []
    for word in by_confidence:
        if any(_iou(word.bbox, other.bbox) > 0.5 and word.norm == other.norm for other in kept):
            continue
        if any(_iou(word.bbox, other.bbox) > 0.72 for other in kept):
            continue
        kept.append(word)
    kept.sort(key=lambda word: ranks[id(word)])
    return kept
