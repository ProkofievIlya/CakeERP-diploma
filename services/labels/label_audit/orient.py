"""Поворот макета, щоб текст, який звіряється, лежав горизонтально.

На круглій етикетці великий логотип може лежати, а склад — стояти.
Дивимось на найщільніший абзац темного тексту на білому: це склад і таблиця,
а не назва. Якщо цей абзац вертикальний, крутимо сторінку так, щоб він
читався. Уже горизонтальний аркуш через вузький боковий клапан не чіпаємо.
Догори ногами крутимо лише тоді, коли Tesseract у цьому впевнений.
Ручний поворот (quarter_turns) лишається на випадок слабкого знімка.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile

import cv2
import numpy as np

from label_audit.ocr_engine import (
    OcrError,
    _downscale,
    _rotate_cw,
    _tess_temp,
    find_tesseract,
    run_hidden,
    tessdata_dir,
)

log = logging.getLogger("label_audit.orient")

_CYRILLIC_WORD = re.compile(r"[а-яіїєґ]{4,}", re.IGNORECASE)
# етикетка латиницею (німецька, польська): ті самі «цілі слова», але латинські
_LATIN_WORD = re.compile(r"[a-zäöüßąćęłńóśźż]{4,}", re.IGNORECASE)


def _is_latin(languages: str) -> bool:
    return not any(code in languages for code in ("ukr", "rus"))


def rotate_image(image: np.ndarray, turns: int) -> np.ndarray:
    return _rotate_cw(image, turns)


def text_is_sideways(image: np.ndarray) -> bool:
    """Рядки стоять вертикально: поворот на 90° робить їх горизонтальними."""
    if image.size == 0:
        return False
    gray = _gray(_downscale(image, 800)[0])
    straight = _row_spread(gray)
    turned = _row_spread(_rotate_cw(gray, 1))
    return turned > straight * 1.35 and turned > 20.0


def parse_osd(text: str) -> tuple[int, float] | None:
    """З відповіді Tesseract --psm 0: скільки чвертей за годинниковою і впевненість."""
    degrees = None
    confidence = None
    for line in text.splitlines():
        name, _, value = line.partition(":")
        name = name.strip().lower()
        if name == "rotate":
            try:
                degrees = int(value.strip())
            except ValueError:
                return None
        elif name == "orientation confidence":
            try:
                confidence = float(value.strip())
            except ValueError:
                return None
    if degrees is None or confidence is None:
        return None
    return (degrees // 90) % 4, confidence


def choose_turns(sideways: bool, osd: tuple[int, float] | None) -> int:
    """0..3 за годинниковою. Уже горизонтальний аркуш через слабку відповідь не крутимо."""
    if sideways:
        if osd is not None and osd[0] % 2 == 1 and osd[1] >= 3.0:
            return osd[0]
        return 1
    if osd is not None and osd[0] == 2 and osd[1] >= 10.0:
        return 2
    return 0


def body_text_axis(image: np.ndarray) -> str | None:
    """«horizontal» чи «vertical» у найщільнішого абзацу. None — абзацу немає."""
    found = _body_window(image)
    if found is None:
        return None
    return found[0]


def cyrillic_word_count(text: str) -> int:
    """Скільки у відповіді цілих слів кирилицею. Сміття догори ногами їх майже не дає."""
    return len(_CYRILLIC_WORD.findall(text))


def choose_vertical_turn(score_cw: float, score_ccw: float) -> int:
    """1 — за годинниковою, 3 — проти. Беремо поворот, у якому абзац читається прямо."""
    return 1 if score_cw >= score_ccw else 3


def upright_turns(image: np.ndarray, progress=None, languages: str = "ukr+eng") -> int:
    """Поворот 0..3. progress(частка, текст) — щоб смуга показувала крок, а не просто крутилась.

    languages — мови еталона: для етикетки латиницею «справжні слова» рахуються латиницею.
    """
    _step(progress, 0.12, "Шукаю абзац із текстом")
    axis = body_text_axis(image)
    if axis == "vertical":
        turns = _turn_that_reads(image, progress, languages)
        log.info("Абзац, який звіряється, стоїть вертикально. Поворот %s°", turns * 90)
        return turns
    if axis == "horizontal":
        if _half_turn(image, progress, languages) == 2:
            log.info("Абзац догори ногами. Поворот 180°")
            return 2
        _step(progress, 0.85, "Перевіряю, чи текст не догори ногами")
        return choose_turns(False, _read_osd(image))
    if _is_latin(languages):
        return _latin_turns(image, languages, progress)
    _step(progress, 0.4, "Дивлюся, чи текст стоїть боком")
    sideways = text_is_sideways(image)
    _step(progress, 0.75, "Перевіряю напрям сторінки")
    return choose_turns(sideways, _read_osd(image))


def _latin_turns(image: np.ndarray, languages: str, progress=None) -> int:
    """Етикетка латиницею без явного абзацу (розгортка коробки на кольоровій заливці): читаємо
    зменшену копію з вирівняним тлом у чотирьох поворотах і беремо той, де найбільше цілих слів."""
    from label_audit.flatten import flatten_background

    view = flatten_background(_downscale(image, 2000)[0])
    scores = []
    for turns in range(4):
        _step(progress, 0.3 + 0.15 * turns, f"Пробую поворот {turns * 90}°")
        scores.append(_reading_score(_rotate_cw(view, turns), languages, on_paper=False))
    best = max(range(4), key=lambda k: (scores[k], -k))
    log.info("Слів латиницею за поворотами 0/90/180/270°: %s → %s°", scores, best * 90)
    return best


def _step(progress, fraction: float, message: str) -> None:
    if progress is not None:
        progress(fraction, message)


def rotate_zones(
    zones: list[tuple[float, float, float, float]],
    turns: int,
    width: int,
    height: int,
) -> list[tuple[float, float, float, float]]:
    """Частки сторінки після того самого повороту, що й у знімка. width/height — до повороту."""
    turns %= 4
    if turns == 0 or width <= 0 or height <= 0:
        return list(zones)
    moved = []
    for zone in zones:
        moved.append(_frac_box(zone, turns, width, height))
    return moved


def rotate_box(
    box: tuple[int, int, int, int],
    turns: int,
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    """Рамка слова в пікселях поверненого знімка."""
    turns %= 4
    if turns == 0:
        return box
    x, y, w, h = box
    corners = [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
    mapped = [_forward_pixel(px, py, turns, width, height) for px, py in corners]
    xs = [point[0] for point in mapped]
    ys = [point[1] for point in mapped]
    return (int(min(xs)), int(min(ys)), int(max(xs) - min(xs)), int(max(ys) - min(ys)))


def _frac_box(zone: tuple[float, float, float, float], turns: int, width: int, height: int):
    x, y, w, h = zone
    corners = (
        (x * width, y * height),
        ((x + w) * width, y * height),
        (x * width, (y + h) * height),
        ((x + w) * width, (y + h) * height),
    )
    mapped = [_forward_unit(px, py, turns, width, height) for px, py in corners]
    new_w, new_h = (height, width) if turns % 2 else (width, height)
    xs = [point[0] for point in mapped]
    ys = [point[1] for point in mapped]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    return (x0 / new_w, y0 / new_h, (x1 - x0) / new_w, (y1 - y0) / new_h)


def _forward_unit(x: float, y: float, turns: int, width: int, height: int) -> tuple[float, float]:
    if turns == 1:
        return height - y, x
    if turns == 2:
        return width - x, height - y
    return y, width - x


def _forward_pixel(x: float, y: float, turns: int, width: int, height: int) -> tuple[float, float]:
    """Та сама геометрія, що в cv2.rotate на цілих пікселях."""
    if turns == 1:
        return height - 1 - y, x
    if turns == 2:
        return width - 1 - x, height - 1 - y
    return y, width - 1 - x


def _gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _row_spread(gray: np.ndarray) -> float:
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    _level, binary = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return float(binary.mean(axis=1).var())


def _body_window(
    image: np.ndarray,
) -> tuple[str, tuple[int, int, int, int], np.ndarray] | None:
    """Вісь абзацу, рамка (x, y, сторона, сторона) і сам зменшений знімок."""
    if image.size == 0:
        return None
    small = _downscale(image, 900)[0]
    gray = _gray(small)
    height, width = gray.shape[:2]
    if height < 40 or width < 40:
        return None
    light = cv2.GaussianBlur(gray, (21, 21), 0)
    darker = gray.astype(np.int16) + 18 < light
    text = (darker & (light > 190) & (gray < 170)).astype(np.uint8)
    side = max(40, min(height, width) // 4)
    if height <= side or width <= side:
        return None
    integral = cv2.integral(text)
    best = -1
    origin = (0, 0)
    step = max(8, side // 5)
    for y in range(0, height - side, step):
        for x in range(0, width - side, step):
            ink = int(
                integral[y + side, x + side]
                - integral[y, x + side]
                - integral[y + side, x]
                + integral[y, x]
            )
            if ink > best:
                best = ink
                origin = (x, y)
    if best < 800:
        return None
    x, y = origin
    cell = text[y : y + side, x : x + side].astype(np.float32)
    row_var = float(cell.mean(axis=1).var())
    col_var = float(cell.mean(axis=0).var())
    if col_var > row_var * 1.35:
        axis = "vertical"
    elif row_var > col_var * 1.35:
        axis = "horizontal"
    else:
        return None
    return axis, (x, y, side, side), small


def _turn_that_reads(image: np.ndarray, progress=None, languages: str = "ukr+eng") -> int:
    """90° за годинниковою чи проти: абзац після повороту має читатися, а не стояти догори ногами."""
    found = _body_window(image)
    if found is None:
        return 1
    crop = _paragraph_crop(image, found)
    _step(progress, 0.35, "Читаю текст, поворот на 90°")
    score_cw = _reading_score(_rotate_cw(crop, 1), languages)
    _step(progress, 0.68, "Читаю текст, поворот на 270°")
    score_ccw = _reading_score(_rotate_cw(crop, 3), languages)
    log.info("Слів кирилицею: 90° → %.0f, 270° → %.0f", score_cw, score_ccw)
    return choose_vertical_turn(score_cw, score_ccw)


def _half_turn(image: np.ndarray, progress=None, languages: str = "ukr+eng") -> int:
    """0 або 2. Горизонтальний абзац догори ногами крутимо на 180°."""
    found = _body_window(image)
    if found is None:
        return 0
    crop = _paragraph_crop(image, found)
    _step(progress, 0.35, "Читаю текст як є")
    upright = _reading_score(crop, languages)
    _step(progress, 0.68, "Читаю текст, поворот на 180°")
    upside = _reading_score(_rotate_cw(crop, 2), languages)
    log.info("Слів кирилицею: 0° → %.0f, 180° → %.0f", upright, upside)
    if upside >= 4 and upside > upright * 1.5:
        return 2
    return 0


def _paragraph_crop(image: np.ndarray, found: tuple) -> np.ndarray:
    _axis, (x, y, box_w, box_h), small = found
    scale_y = image.shape[0] / small.shape[0]
    scale_x = image.shape[1] / small.shape[1]
    height, width = image.shape[:2]
    span = max(box_w, box_h) * 2.2
    cx = x + box_w / 2
    cy = y + box_h / 2
    x0 = int(max(0, (cx - span / 2) * scale_x))
    y0 = int(max(0, (cy - span / 2) * scale_y))
    x1 = int(min(width, (cx + span / 2) * scale_x))
    y1 = int(min(height, (cy + span / 2) * scale_y))
    crop = image[y0:y1, x0:x1]
    return crop if crop.size else image


def _on_paper(image: np.ndarray) -> np.ndarray:
    """Лишаємо темний текст на світлому полі. Малюнок навколо абзаца прибираємо."""
    gray = _gray(image)
    light = cv2.GaussianBlur(gray, (31, 31), 0)
    kept = image.copy()
    kept[light <= 165] = 255
    return kept


def _reading_score(image: np.ndarray, languages: str = "ukr+eng", on_paper: bool = True) -> float:
    """Скільки справжніх слів кирилицею (латиницею — для етикетки латиницею). Сміття не рахується."""
    latin = _is_latin(languages)
    try:
        tess = find_tesseract()
        data_dir = tessdata_dir()
    except OcrError:
        return 0.0
    view, _scale = _downscale(_on_paper(image) if on_paper else image, 1200 if on_paper else 2000)
    fd, png_path = tempfile.mkstemp(suffix=".png", dir=_tess_temp())
    os.close(fd)
    try:
        ok, encoded = cv2.imencode(".png", view)
        if not ok:
            return 0.0
        encoded.tofile(png_path)
        completed = run_hidden(
            [tess, png_path, "stdout", "-l", languages if latin else "ukr+eng", "--tessdata-dir", data_dir, "--psm", "6"],
            25,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.info("Напрям абзацу не прочитано: %s", exc)
        return 0.0
    finally:
        try:
            os.remove(png_path)
        except OSError:
            pass
    text = completed.stdout.decode("utf-8", errors="replace")
    if latin:
        return float(len(_LATIN_WORD.findall(text)))
    return float(cyrillic_word_count(text))


def _read_osd(image: np.ndarray) -> tuple[int, float] | None:
    try:
        tess = find_tesseract()
        data_dir = tessdata_dir()
    except OcrError as exc:
        log.info("Положення тексту без Tesseract: %s", exc)
        return None
    small, _scale = _downscale(image, 1200)
    fd, png_path = tempfile.mkstemp(suffix=".png", dir=_tess_temp())
    os.close(fd)
    try:
        ok, encoded = cv2.imencode(".png", small)
        if not ok:
            return None
        encoded.tofile(png_path)
        completed = run_hidden(
            [tess, png_path, "stdout", "-l", "osd", "--tessdata-dir", data_dir, "--psm", "0"],
            25,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.info("Орієнтацію сторінки не прочитано: %s", exc)
        return None
    finally:
        try:
            os.remove(png_path)
        except OSError:
            pass
    parsed = parse_osd(completed.stdout.decode("utf-8", errors="replace"))
    if parsed is None:
        err = completed.stderr.decode("utf-8", errors="replace")[:240]
        log.info("Tesseract не назвав поворот сторінки: %s", err)
    else:
        log.info("Поворот сторінки: %s°, впевненість %.1f", parsed[0] * 90, parsed[1])
    return parsed
