"""Кроки звірки разом: еталон, макет, порівняння, протокол."""

from __future__ import annotations

import copy
import logging
import os
import time
from dataclasses import replace

import numpy as np

from label_audit import paddle_ocr
from label_audit.comparator import compare
from label_audit.decisions import apply_absences, file_digest, mark_dismissed, recount
from label_audit.flatten import flatten_background
from label_audit.languages import pick_languages
from label_audit.models import AuditOptions, AuditResult, OcrBlock, OcrWord, ReferenceDoc
from label_audit.ocr_cache import load_blocks, store_blocks
from label_audit.ocr_engine import (
    OcrError,
    image_warnings,
    load_bgr,
    reading_failures,
    recognize,
    small_text_warning,
    stack_pages,
    tessdata_flavor,
)
from label_audit.orient import rotate_box, rotate_image, rotate_zones, upright_turns
from label_audit.prefs import checker_name
from label_audit.reference_loader import load_reference
from label_audit.regions import load_region
from label_audit.report_writer import save_reports
from label_audit.verifier import verify_issues
from label_audit.zones import load_zones, words_outside_zones

log = logging.getLogger("label_audit")


def _digest_or_blank(path: str) -> str:
    try:
        return file_digest(path)
    except OSError:
        return ""


# Текстовий шар покриває стільки слів еталона — OCR не потрібен.
_LAYER_ENOUGH = 0.85


def _region_pixels(region, width: int, height: int) -> tuple[int, int, int, int] | None:
    if not region:
        return None
    x, y, w, h = (float(value) for value in region)
    x0 = max(0, int(round(x * width)))
    y0 = max(0, int(round(y * height)))
    x1 = min(width, int(round((x + w) * width)))
    y1 = min(height, int(round((y + h) * height)))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return None
    if (x1 - x0) * (y1 - y0) >= 0.98 * width * height:
        return None
    return (x0, y0, x1 - x0, y1 - y0)


def _center_in(bbox, box) -> bool:
    x, y, w, h = bbox
    bx, by, bw, bh = box
    cx, cy = x + w / 2, y + h / 2
    return bx <= cx <= bx + bw and by <= cy <= by + bh


def _cache_variant(region, flavor: str) -> str:
    parts = []
    if flavor and flavor != "standard":
        parts.append(flavor)
    if region:
        parts.append("r" + "-".join(f"{value:.4f}" for value in region).replace(".", ""))
    return "_".join(parts)


def _layer_coverage(words: list[OcrWord], reference: ReferenceDoc) -> float:
    if not words:
        return 0.0
    from label_audit.comparator import _unglue_bits
    from label_audit.textnorm import normalize_token

    def norms(texts):
        out = []
        for text in texts:
            for bit in _unglue_bits(text):
                norm = normalize_token(bit)
                if norm:
                    out.append(norm)
        return out

    present = set(norms(word.text for word in words))
    wanted = [norm for norm in norms(token.text for token in reference.tokens) if len(norm) >= 4]
    if not wanted:
        return 0.0
    return sum(1 for norm in wanted if norm in present) / len(wanted)


# Звичайне читання знайшло менше такої частки слів еталона: пробуємо вирівняти кольорове тло.
_FLAT_RETRY = 0.5
# найбільший розмір аркуша для повторного читання, пікселів
_FLAT_MAX_PIXELS = 16_000_000


def _read_flat(image: np.ndarray, languages: str, cancel=None) -> list[OcrBlock]:
    """Читання вирівняного аркуша: прямо й догори дриґом (клапани коробки друкують перевернутими).

    Поворот полів тут не шукається: на розгортці коробки поле з різними напрямками тексту
    «вгадувало» 90° і читало візерунок замість літер.
    """
    import cv2

    factor = 1.0
    pixels = image.shape[0] * image.shape[1]
    if pixels > _FLAT_MAX_PIXELS:
        # повторне читання — у меншій роздільності: літери етикетки й так ≥ 400 dpi, а пам'яті вдвічі менше
        scale = (_FLAT_MAX_PIXELS / pixels) ** 0.5
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        factor = 1 / scale
    flat = flatten_background(image)
    del image
    upright = recognize(flat, languages=languages, search_rotations=False, cancel=cancel)
    if cancel and cancel():
        return upright
    height, width = flat.shape[:2]
    turned = recognize(
        np.ascontiguousarray(flat[::-1, ::-1]), languages=languages, search_rotations=False, cancel=cancel
    )
    known = [word for block in upright for word in block.words]
    blocks = list(upright)
    for block in turned:
        words = []
        for word in block.words:
            x, y, w, h = word.bbox
            word.bbox = (width - x - w, height - y - h, w, h)
            if not any(_box_iou(word.bbox, other.bbox) > 0.3 for other in known):
                words.append(word)
        if words:
            blocks.append(OcrBlock(50_000 + block.block_id, words, block.origin))
    if factor != 1.0:
        _map_blocks(blocks, 0, 0, factor)
    return blocks


def _box_iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union else 0.0


def _merge_text_layer(blocks: list[OcrBlock], layer_words: list[OcrWord]) -> list[OcrBlock]:
    """Слова з PDF точні. OCR-слова, що лежать на них, прибираються, решта лишається."""
    boxes = [word.bbox for word in layer_words]

    def covered(word: OcrWord) -> bool:
        x, y, w, h = word.bbox
        cx, cy = x + w / 2, y + h / 2
        for bx, by, bw, bh in boxes:
            pad = max(2, int(bh * 0.3))
            if bx - pad <= cx <= bx + bw + pad and by - pad <= cy <= by + bh + pad:
                return True
        return False

    merged: list[OcrBlock] = []
    for block in blocks:
        words = [word for word in block.words if not covered(word)]
        if words:
            merged.append(OcrBlock(block.block_id, words, block.origin))
    merged.insert(0, OcrBlock(40_000, list(layer_words), "pdf-text"))
    return merged


def _image_for_reading(image, region_box, image_path, pdf_pages, offsets, turns, raw_width, raw_height):
    """Що саме читати OCR. Для області PDF — той самий шматок з вектора у високій роздільності.

    Друге значення — як повернути рамки слів у координати показаного макета:
    (зсув x, зсув y, множник) або None.
    """
    if region_box is None:
        return image, None
    x, y, w, h = region_box
    crop = image[y : y + h, x : x + w].copy()
    page_index, raw_box = _region_page(region_box, pdf_pages, offsets, turns, raw_width, raw_height)
    if page_index is not None:
        from label_audit.pdf_source import render_region

        try:
            rendered = render_region(image_path, page_index, raw_box, pdf_pages[page_index].scale)
        except Exception as exc:
            log.warning("Область PDF не відрендерено заново: %s", exc)
            rendered = None
        if rendered is not None:
            sharp, factor = rendered
            sharp = rotate_image(sharp, turns)
            log.info("Область PDF читається у %.1f раза детальніше", factor)
            return sharp, (x, y, 1.0 / factor)
    return crop, (x, y, 1.0)


def _shape_only(array: np.ndarray) -> np.ndarray:
    """Масив тієї самої форми без пам'яті під пікселі (усі «пікселі» — один нуль): для .shape після звільнення."""
    return np.lib.stride_tricks.as_strided(np.zeros(1, dtype=array.dtype), shape=array.shape, strides=(0,) * array.ndim)


def _region_page(region_box, pdf_pages, offsets, turns, raw_width, raw_height):
    """Сторінка PDF, на якій цілком лежить область, і рамка в пікселях цієї сторінки до повороту."""
    if not pdf_pages:
        return None, None
    from label_audit.ocr_engine import _map_box_from_rotation

    raw = _map_box_from_rotation(region_box, turns, raw_width, raw_height)
    x, y, w, h = (int(round(value)) for value in raw)
    for index, page in enumerate(pdf_pages):
        top = offsets[index] if index < len(offsets) else 0
        height, width = page.image.shape[:2]
        if y >= top - 2 and y + h <= top + height + 2 and x + w <= width + 2:
            box = (max(0, x), max(0, y - top), min(w, width - max(0, x)), min(h, height - max(0, y - top)))
            return index, box
    return None, None


def _map_blocks(blocks: list[OcrBlock], dx: int, dy: int, factor: float) -> None:
    for block in blocks:
        for word in block.words:
            bx, by, bw, bh = word.bbox
            word.bbox = (
                int(round(dx + bx * factor)),
                int(round(dy + by * factor)),
                max(1, int(round(bw * factor))),
                max(1, int(round(bh * factor))),
            )
            if word.stroke is not None:
                word.stroke = word.stroke * factor


def run_audit(
    image_path: str,
    reference_path: str,
    options: AuditOptions | None = None,
    progress=None,
    cancel=None,
    report_dir: str | None = None,
) -> tuple[AuditResult, np.ndarray]:
    options = options or AuditOptions()
    started = time.perf_counter()

    def report(fraction: float, message: str) -> None:
        if progress:
            progress(fraction, message)

    report(0.02, "Читаю еталон")
    reference = load_reference(
        reference_path,
        progress=(lambda fraction, message: report(0.02 + 0.02 * fraction, message)) if progress else None,
    )
    if cancel and cancel():
        raise RuntimeError("Перевірку зупинено.")

    report(0.04, "Відкриваю макет")
    is_pdf = image_path.lower().endswith(".pdf")
    pdf_pages = []
    if is_pdf:
        from label_audit.pdf_source import render_pages

        try:
            pdf_pages = render_pages(image_path)
        except RuntimeError as exc:
            raise OcrError(str(exc)) from exc
        if not pdf_pages:
            raise OcrError("У PDF немає сторінок.")
        pages = [page.image for page in pdf_pages]
    else:
        pages = load_bgr(image_path)
    image, offsets = stack_pages(pages)
    raw_height, raw_width = image.shape[:2]
    languages = pick_languages(reference, options.languages)
    turns = (
        upright_turns(image, languages=languages) if options.quarter_turns is None else int(options.quarter_turns) % 4
    )
    if turns:
        report(0.05, f"Повертаю макет на {turns * 90}°, щоб текст ліг горизонтально")
        image = rotate_image(image, turns)
        log.info("Макет повернуто на %s°", turns * 90)
    # Сторінки далі потрібні лише як розміри: пікселі відпускаємо (на 18 Мп це ≈ 55 МБ на сервері з 512 МБ).
    page_count = len(pages)
    del pages
    for page in pdf_pages:
        page.image = _shape_only(page.image)
    image_sha = _digest_or_blank(image_path)
    reference_sha = _digest_or_blank(reference_path)
    options = replace(options, languages=languages)
    log.info("Мови розпізнавання: %s", options.languages)
    notes_early: list[str] = []

    if options.region is None and options.use_saved_region:
        saved = load_region(image_sha)
        if saved is not None:
            options = replace(options, region=rotate_zones([saved], turns, raw_width, raw_height)[0])
    region_box = _region_pixels(options.region, image.shape[1], image.shape[0])
    if region_box is not None:
        log.info("Читаю тільки виділену область: %s", region_box)

    layer_words: list[OcrWord] = []
    if is_pdf and options.use_pdf_text:
        from label_audit.pdf_source import text_layer_words

        try:
            layer_words = text_layer_words(image_path, pdf_pages, offsets)
        except Exception as exc:  # текстовий шар — підказка, без нього працює OCR
            log.warning("Текстовий шар PDF не прочитано: %s", exc)
            layer_words = []
        for word in layer_words:
            word.bbox = rotate_box(word.bbox, turns, raw_width, raw_height)
        if region_box is not None:
            layer_words = [word for word in layer_words if _center_in(word.bbox, region_box)]
    elif not is_pdf and options.text_layer:
        layer_words = [copy.copy(word) for word in options.text_layer]
        for word in layer_words:
            word.bbox = rotate_box(word.bbox, turns, raw_width, raw_height)
        if region_box is not None:
            layer_words = [word for word in layer_words if _center_in(word.bbox, region_box)]
    layer_share = _layer_coverage(layer_words, reference)
    if layer_words:
        log.info("Текстовий шар PDF: %s слів, покриває %.0f%% еталона", len(layer_words), layer_share * 100)

    paddle = paddle_ocr.use_for(options.languages)
    variant = _cache_variant(options.region, "pp6" if paddle else tessdata_flavor())
    blocks: list[OcrBlock] | None
    if layer_share >= _LAYER_ENOUGH:
        report(0.8, "Текст узято з PDF без розпізнавання. Звіряю з еталоном")
        blocks = []
        notes_early.append(
            "Текст макета взято з текстового шару PDF: це точні літери і точний жирний шрифт, без розпізнавання."
        )
    else:
        blocks = (
            load_blocks(image_sha, options.languages, options.search_rotations, turns, variant)
            if options.use_cache
            else None
        )
        if blocks is not None:
            report(0.8, "Текст цього макета вже прочитано. Звіряю з еталоном")
            log.info("Читання взято з пам’яті файлу %s", os.path.basename(image_path))
        else:
            ocr_image, mapping = _image_for_reading(
                image, region_box, image_path, pdf_pages, offsets, turns, raw_width, raw_height
            )
            blocks = None
            if paddle:
                report(0.3, "Розпізнаю текст латиницею (PP-OCRv6)")
                blocks = paddle_ocr.read_blocks(ocr_image)
                share = _layer_coverage([word for block in blocks for word in block.words], reference)
                log.info("PP-OCRv6 знайшов %.0f%% слів еталона", share * 100)
                if share < _FLAT_RETRY:
                    blocks = None  # мало: читає Tesseract, як без PP-OCRv6
                else:
                    notes_early.append("Текст латиницею розпізнано моделлю PP-OCRv6 (PaddleOCR).")
            if blocks is None:
                paddle = False
                variant = _cache_variant(options.region, tessdata_flavor())
                blocks = recognize(
                    ocr_image,
                    languages=options.languages,
                    search_rotations=options.search_rotations,
                    progress=lambda fraction, message: report(0.05 + fraction * 0.78, message),
                    cancel=cancel,
                )
                share = _layer_coverage([word for block in blocks for word in block.words], reference)
            if cancel and cancel():
                raise RuntimeError("Перевірку зупинено.")
            if share < _FLAT_RETRY and not paddle:
                report(0.6, "Тло кольорове: читаю ще раз як чорне на білому")
                flat_blocks = _read_flat(ocr_image, options.languages, cancel)
                flat_share = _layer_coverage([word for block in flat_blocks for word in block.words], reference)
                log.info("Читання на вирівняному тлі: %.0f%% еталона (було %.0f%%)", flat_share * 100, share * 100)
                if flat_share >= share + 0.1:
                    blocks = flat_blocks
                    notes_early.append(
                        "Текст на кольоровому тлі прочитано після вирівнювання тла (літери — чорним на білому)."
                    )
            if mapping is not None:
                _map_blocks(blocks, *mapping)
            failures = reading_failures()
            if failures:
                # Неповне читання не зберігаємо: інакше наступна перевірка взяла б його з пам’яті.
                log.warning("Tesseract не відповів %s раз(и); читання не збережено в пам’ять", failures)
                notes_early.append(
                    f"Розпізнавання {failures} раз(и) не відповіло (можливо, комп’ютер засинав). "
                    "Частина тексту могла не прочитатися: перевірте цей макет ще раз."
                )
            elif options.use_cache:
                store_blocks(image_sha, options.languages, options.search_rotations, blocks, turns, variant)
    if layer_words:
        blocks = _merge_text_layer(blocks, layer_words)
        if layer_share < _LAYER_ENOUGH and layer_share >= 0.2:
            notes_early.append(
                f"Частину тексту ({layer_share:.0%} слів еталона) взято з текстового шару PDF, решту прочитано з кривих."
            )
    if cancel and cancel():
        raise RuntimeError("Перевірку зупинено.")
    zones = rotate_zones(load_zones(reference_sha), turns, raw_width, raw_height)
    if zones:
        blocks = words_outside_zones(blocks, zones, (image.shape[1], image.shape[0]))
        log.info("Зон «не читати»: %s", len(zones))

    report(0.86, "Звіряю текст і жирне накреслення")
    issues, stats, notes = compare(reference, blocks, image, options)
    notes.extend(notes_early)
    if not layer_words or layer_share < _LAYER_ENOUGH:
        notes.extend(image_warnings(image))
        small = "" if (is_pdf and region_box is not None) else small_text_warning(blocks)
        if small:
            notes.append(small)
    if region_box is not None:
        notes.append("Звірено тільки виділену область макета.")
    report(0.9, "Перевіряю спірні знаки за формою літери")
    issues = verify_issues(issues, blocks, image)
    stats.critical = sum(1 for issue in issues if issue.severity == "critical")
    stats.warning = sum(1 for issue in issues if issue.severity == "warning")
    stats.info = sum(1 for issue in issues if issue.severity == "info")
    stats.bold_bad = sum(1 for issue in issues if issue.kind == "bold")
    stats.review = sum(1 for issue in issues if issue.kind == "review")
    stats.number_bad = sum(1 for issue in issues if issue.kind == "number")
    if page_count > 1:
        notes.append(f"У файлі макета {page_count} сторінок. Їх звірено як один аркуш.")
    hidden = 0
    if options.use_decisions and reference_sha:
        hidden = mark_dismissed(issues, reference_sha)
        confirmed = apply_absences(issues, reference_sha)
        if hidden:
            notes.append(
                f"Сховано за рішенням перевіряльника: {hidden}. "
                "Це не автоматичне прощення: інше число або інше слово з’явиться знову."
            )
        if confirmed:
            notes.append(
                f"Підтверджено, що на макеті немає тексту: {confirmed}. "
                "Це рішення перевіряльника, його можна повернути."
            )
    recount(stats, issues)
    if zones:
        notes.append(f"Зон «не читати» на цьому еталоні: {len(zones)}.")
    if turns:
        notes.append(f"Макет повернуто на {turns * 90}°, щоб текст ліг горизонтально.")
    issues.sort(
        key=lambda issue: (
            issue.dismissed,
            {"critical": 0, "warning": 1, "info": 2}.get(issue.severity, 3),
            issue.kind,
        )
    )

    result = AuditResult(
        image_path=os.path.abspath(image_path),
        reference_path=os.path.abspath(reference_path),
        image_size=(image.shape[1], image.shape[0]),
        reference=reference,
        blocks=blocks,
        issues=issues,
        stats=stats,
        notes=notes,
        elapsed_s=time.perf_counter() - started,
        image_sha256=image_sha,
        reference_sha256=reference_sha,
        checked_by=options.checked_by or checker_name(),
        hidden_by_decision=hidden,
        quarter_turns=turns,
    )
    report(0.93, "Зберігаю протокол")
    directory = report_dir or os.path.join(os.path.dirname(os.path.abspath(reference_path)), "Звірка")
    try:
        save_reports(result, image, directory)
    except OSError as exc:
        log.warning("Не вдалося зберегти протокол поруч з еталоном: %s", exc)
        fallback = os.path.join(os.path.dirname(os.path.abspath(image_path)), "Звірка")
        save_reports(result, image, fallback)
    report(1.0, "Готово")
    result.elapsed_s = time.perf_counter() - started
    return result, image
