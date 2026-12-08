"""Звірка «макет у макет»: оригінал і новий макет попіксельно, без розпізнавання тексту.

Як читається результат:
• векторний шар (текст, лінії, заливки) порівнюється окремо від фото;
• зміна форми (контурів) у векторі — це зміна тексту чи графіки, вона критична;
• та сама форма іншого кольору — зміна кольору (фон, лінії, колір напису);
• довгі тонкі лінії (висічка, контур розгортки) — окремий пункт;
• фото й растрові орнаменти — окремий пункт «зображення різні»;
• штрихкоди читаються з обох макетів і звіряються з контрольною цифрою.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime

import cv2
import numpy as np

from label_audit.barcodes import Barcode, find_barcodes
from label_audit.pdf_layers import LayoutRender, file_digest, load_layout

log = logging.getLogger("label_audit.layout")

# Різниця кольору (0..255 за найгіршим каналом), з якої піксель вважається зміненим.
COLOR_THRESHOLD = 40
# Різниця, нижче якої зміна вважається відтінком (фон став світлішим/яскравішим).
TONE_THRESHOLD = 10
# Довга лінія — від стількох міліметрів.
LINE_MIN_MM = 6.0
# Найменша пляма зміни форми, мм² (точка 6-го кеглю ≈ 0,06 мм²).
MIN_SHAPE_MM2 = 0.015
# Для двох растрів (JPG, скан): пляма від 0,06 мм² (точка 6-го кеглю) і товщина штриха — від +25 %.
RASTER_MIN_SHAPE_MM2 = 0.06
RASTER_THICKNESS = 0.25
# Пляма змін на растрі, ширша й вища за це (мм), — графіка, а не текст.
RASTER_GRAPHIC_MM = 8.0
# Строгий прохід: підозрілі місця перемальовуються з PDF у цій роздільності (ТЗ — від 600 dpi;
# малюються лише дрібні ділянки, тому 1200 dpi коштує мілісекунди).
STRICT_DPI = 1200.0
# Найменша зміна форми в строгому проході, мм²: стерта частинка букви 0,06–0,1 мм.
STRICT_MIN_MM2 = 0.003
# Слабка різниця на 300 dpi, з якої місце стає кандидатом: стертий шматочок букви
# 0,1 мм на 300 dpi дає лише часткові пікселі з різницею 15–35.
STRICT_WEAK = 12
# Кандидат — пляма не більша за стільки мм по кожній стороні (більше — це вже не дрібниця).
STRICT_MAX_MM = 5.0
STRICT_MAX_PLACES = 150
# Якщо перший прохід уже знайшов стільки змін тексту, строгий прохід не потрібен.
STRICT_SKIP_ABOVE = 20


@dataclass
class DiffRegion:
    kind: str  # text | color | line | line_color | image | hidden | other
    box: tuple[int, int, int, int]  # x, y, w, h у пікселях
    pixels: int
    strength: int = 0  # найбільша різниця кольору всередині

    def box_mm(self, dpi: float) -> tuple[float, float, float, float]:
        k = 25.4 / dpi
        return tuple(round(v * k, 1) for v in self.box)  # type: ignore[return-value]


@dataclass
class ToneChange:
    share: float  # частка сторінки, де змінився відтінок
    before: tuple[int, int, int]  # RGB
    after: tuple[int, int, int]
    delta: int


@dataclass
class LayoutComparison:
    original: str
    layout: str
    dpi: float
    original_digest: str = ""
    layout_digest: str = ""
    original_size_mm: tuple[float, float] = (0.0, 0.0)
    layout_size_mm: tuple[float, float] = (0.0, 0.0)
    size_match: bool = True
    aligned: bool = False
    layers_separated: bool = False
    text_regions: list[DiffRegion] = field(default_factory=list)
    color_regions: list[DiffRegion] = field(default_factory=list)
    line_regions: list[DiffRegion] = field(default_factory=list)
    image_regions: list[DiffRegion] = field(default_factory=list)
    hidden_regions: list[DiffRegion] = field(default_factory=list)
    other_regions: list[DiffRegion] = field(default_factory=list)
    images_before: int = 0
    images_after: int = 0
    images_changed: bool = False
    strict_checked: int = 0  # скільки місць перевірено строгим проходом
    strict_found: int = 0  # скільки з них виявились зміною тексту
    tone: ToneChange | None = None
    barcodes_before: list[Barcode] = field(default_factory=list)
    barcodes_after: list[Barcode] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    checked_at: str = ""
    checked_by: str = ""
    # Растри для протоколу (BGR, один розмір).
    full_before: np.ndarray | None = None
    full_after: np.ndarray | None = None
    # Для вікна: новий макет із рамками, зменшений (після протоколу повні растри звільняються).
    preview: np.ndarray | None = None

    @property
    def text_ok(self) -> bool:
        return not self.text_regions

    @property
    def barcodes_ok(self) -> bool:
        before = sorted(b.code for b in self.barcodes_before)
        after = sorted(b.code for b in self.barcodes_after)
        return before == after and all(b.valid for b in self.barcodes_after)

    @property
    def verdict(self) -> str:
        if not self.text_ok or not self.barcodes_ok:
            return "РОЗБІЖНОСТІ"
        if self.images_changed or self.color_regions or self.line_regions or self.tone or self.other_regions:
            return "ТЕКСТ ЗБІГАЄТЬСЯ, Є ІНШІ ЗМІНИ"
        return "ЗБІГАЄТЬСЯ ПОВНІСТЮ"


# ----------------------------------------------------------------- пари файлів

_ARTICLE = re.compile(r"\d{3,}(?:[_ ]\d{3,})*")


def article_keys(name: str) -> set[str]:
    """Артикули з імені файла: «9126_0190_ACME…» → {"91260190", "9126", "0190"}.

    Беруться групи щонайменше з 3 цифр, з’єднані «_» або пробілом; «2x95g» не артикул.
    """
    stem = os.path.splitext(os.path.basename(name))[0]
    keys: set[str] = set()
    for match in _ARTICLE.finditer(stem):
        joined = re.sub(r"[_ ]", "", match.group(0))
        if len(joined) >= 6:
            keys.add(joined)
    return keys


def _name_words(name: str) -> set[str]:
    stem = os.path.splitext(os.path.basename(name))[0].casefold()
    noise = {"vector", "view", "neue", "new", "abb", "abbildung", "picture", "final", "copy", "копия", "копія", "v"}
    return {w for w in re.split(r"[^0-9a-zа-яіїєґ]+", stem) if len(w) >= 3 and w not in noise}


def match_pairs(originals: list[str], layouts: list[str]) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Пари «оригінал → новий макет» за артикулом, а без артикула — за словами в імені.

    Повертає пари, оригінали без пари і макети без пари.
    """
    pairs: list[tuple[str, str]] = []
    free_orig = list(originals)
    free_new: list[str] = []
    for layout in layouts:
        keys = article_keys(layout)
        candidates = [o for o in free_orig if keys & article_keys(o)] if keys else []
        if len(candidates) > 1:
            words = _name_words(layout)
            candidates.sort(key=lambda o: -len(words & _name_words(o)))
        if not candidates:
            words = _name_words(layout)
            scored = [(len(words & _name_words(o)), o) for o in free_orig]
            scored = [item for item in scored if item[0] >= 2]
            scored.sort(key=lambda item: -item[0])
            if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
                candidates = [scored[0][1]]
        if candidates:
            chosen = candidates[0]
            pairs.append((chosen, layout))
            free_orig.remove(chosen)
        else:
            free_new.append(layout)
    return pairs, free_orig, free_new


def _created(path: str) -> float:
    """Дата створення з PDF (CreationDate), інакше дата зміни файла."""
    if path.lower().endswith(".pdf"):
        try:
            import pypdfium2 as pdfium

            document = pdfium.PdfDocument(path)
            try:
                stamp = document.get_metadata_dict().get("CreationDate", "")
            finally:
                document.close()
            digits = re.sub(r"\D", "", stamp)[:14]
            if len(digits) >= 8:
                return datetime.strptime(digits.ljust(14, "0"), "%Y%m%d%H%M%S").timestamp()
        except Exception:  # pragma: no cover - пошкоджені метадані
            pass
    return os.path.getmtime(path)


_ORIGINAL_HINTS = ("vector_view", "original", "оригінал", "оригинал", "затвердж", "утвержд", "старий", "старый", "_old", " old")
_NEW_HINTS = ("neue", "new", "нов", "abbildung", "picture", "_v2", " v2", "змін", "измен")


def _hint(path: str) -> str:
    """«original» / «new» за назвою файла, інакше ""."""
    name = os.path.splitext(os.path.basename(path))[0].casefold()
    is_new = any(word in name for word in _NEW_HINTS)
    is_original = any(word in name for word in _ORIGINAL_HINTS)
    if is_new and not is_original:
        return "new"
    if is_original and not is_new:
        return "original"
    return ""


def order_pair(first: str, second: str) -> tuple[str, str]:
    """(оригінал, новий). Спершу назва («vector_view» / «neue», «new picture»), інакше старіший — оригінал."""
    hints = (_hint(first), _hint(second))
    if hints == ("new", "original") or (hints[0] == "new" and hints[1] == "") or (hints[0] == "" and hints[1] == "original"):
        return second, first
    if hints == ("original", "new") or (hints[0] == "original" and hints[1] == "") or (hints[0] == "" and hints[1] == "new"):
        return first, second
    older, newer = sorted((first, second), key=_created)
    return older, newer


def pairs_from_files(files: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """Вибрані файли → пари «оригінал → новий».

    Два файли — завжди одна пара. Більше — пари за артикулом в імені. Той самий файл чи його точна
    копія ніколи не звіряється сама з собою.
    """
    unique: list[str] = []
    notes: list[str] = []
    seen_paths: set[str] = set()
    digests: dict[str, str] = {}
    for path in files:
        key = os.path.normcase(os.path.abspath(path))
        if key in seen_paths:
            continue
        seen_paths.add(key)
        digest = file_digest(path)
        if digest in digests:
            notes.append(
                f"«{os.path.basename(path)}» — точна копія «{os.path.basename(digests[digest])}», пропущено."
            )
            continue
        digests[digest] = path
        unique.append(path)
    if len(unique) < 2:
        return [], notes + ["Для звірки потрібні два різні файли: оригінал і новий макет."]
    if len(unique) == 2:
        return [order_pair(*unique)], notes
    groups: dict[str, list[str]] = {}
    loose: list[str] = []
    for path in sorted(unique):
        keys = sorted(article_keys(path), key=len, reverse=True)
        if keys:
            groups.setdefault(keys[0], []).append(path)
        else:
            loose.append(path)
    pairs: list[tuple[str, str]] = []
    for key, members in sorted(groups.items()):
        if len(members) == 2:
            pairs.append(order_pair(*members))
        elif len(members) == 1:
            notes.append(f"Немає пари для «{os.path.basename(members[0])}» (артикул {key}).")
        else:
            originals = [m for m in members if _hint(m) == "original"]
            news = [m for m in members if _hint(m) == "new"]
            if len(originals) == 1 and len(news) == len(members) - 1:
                pairs.extend((originals[0], new) for new in news)
            else:
                names = ", ".join(os.path.basename(p) for p in members)
                notes.append(f"Артикул {key}: файлів {len(members)} ({names}). Виберіть пару окремо.")
    for path in loose:
        notes.append(f"У «{os.path.basename(path)}» немає артикула — виберіть його разом із парою окремо.")
    return pairs, notes


def pairs_in_folder(folder: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Одна папка з обома версіями: пари за артикулом, оригінал — за назвою або старіший."""
    from label_audit.pdf_layers import LAYOUT_EXTENSIONS

    files = sorted(
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if os.path.splitext(name)[1].lower() in LAYOUT_EXTENSIONS and os.path.isfile(os.path.join(folder, name))
    )
    if len(files) == 2:
        # Дві версії без спільного артикула в одній папці — теж пара.
        return pairs_from_files(files)
    return pairs_from_files(files) if files else ([], [])


def pairs_in_folders(originals_dir: str, layouts_dir: str) -> tuple[list[tuple[str, str]], list[str]]:
    if os.path.normcase(os.path.abspath(originals_dir)) == os.path.normcase(os.path.abspath(layouts_dir)):
        # Та сама папка двічі: інакше кожен файл знайшов би за артикулом сам себе.
        return pairs_in_folder(originals_dir)
    from label_audit.pdf_layers import LAYOUT_EXTENSIONS

    def listing(folder: str) -> list[str]:
        return sorted(
            os.path.join(folder, n)
            for n in os.listdir(folder)
            if os.path.splitext(n)[1].lower() in LAYOUT_EXTENSIONS and os.path.isfile(os.path.join(folder, n))
        )

    pairs, lone_orig, lone_new = match_pairs(listing(originals_dir), listing(layouts_dir))
    notes = [f"Оригінал без нового макета: «{os.path.basename(p)}»." for p in lone_orig]
    notes += [f"Новий макет без оригінала: «{os.path.basename(p)}»." for p in lone_new]
    return pairs, notes


# ------------------------------------------------------------------- звірка


def compare_layouts(
    original: str,
    layout: str,
    dpi: float = 300.0,
    checked_by: str = "",
    progress=None,
) -> LayoutComparison:
    """Повна звірка двох макетів (перша сторінка кожного)."""

    def step(fraction: float, message: str) -> None:
        if progress is not None:
            progress(fraction, message)

    result = LayoutComparison(original=original, layout=layout, dpi=dpi)
    result.checked_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    result.checked_by = checked_by
    step(0.02, "Відбитки файлів")
    result.original_digest = file_digest(original)
    result.layout_digest = file_digest(layout)
    if result.original_digest == result.layout_digest:
        result.notes.append("Файли однакові байт у байт.")
    step(0.08, "Рендер оригінала")
    before = load_layout(original, dpi)
    step(0.25, "Рендер нового макета")
    after = load_layout(layout, dpi)
    result.original_size_mm = (round(before.width_mm, 1), round(before.height_mm, 1))
    result.layout_size_mm = (round(after.width_mm, 1), round(after.height_mm, 1))
    for render in (before, after):
        if render.page_count > 1:
            result.notes.append(
                f"У «{os.path.basename(render.path)}» сторінок {render.page_count}; звірено першу."
            )
    result.size_match = (
        abs(before.width_mm - after.width_mm) <= 0.5 and abs(before.height_mm - after.height_mm) <= 0.5
    )
    if not result.size_match:
        result.notes.append(
            "Розмір сторінки різний: {:.1f}×{:.1f} мм і {:.1f}×{:.1f} мм. Новий макет приведено до розміру оригінала;"
            " перевірте масштаб окремо.".format(*result.original_size_mm, *result.layout_size_mm)
        )
    step(0.4, "Суміщення")
    _fit(before, after, result)
    result.full_before = before.full
    result.full_after = after.full
    result.layers_separated = before.vector is not None and after.vector is not None
    result.images_before = len(before.image_boxes)
    result.images_after = len(after.image_boxes)
    step(0.5, "Порівняння тексту й графіки")
    _classify(before, after, result)
    step(0.85, "Штрихкоди")
    result.barcodes_before = find_barcodes(before.full)
    result.barcodes_after = find_barcodes(after.full)
    if not result.barcodes_before and not result.barcodes_after:
        result.notes.append("Штрихкод EAN на макетах не знайдено.")
    elif not result.barcodes_ok:
        result.notes.append("Штрихкоди різні або контрольна цифра не сходиться.")
    if not result.layers_separated:
        result.notes.append(
            "Макет растровий (фото чи скан): текст і фото не розділити на шари. Великі плями позначено як"
            " зображення; дрібні — як можливі зміни тексту."
        )
    step(1.0, "Готово")
    return result


def _fit(before: LayoutRender, after: LayoutRender, result: LayoutComparison) -> None:
    """Приводить новий макет до пікселів оригінала: розмір і, для растрів, зсув."""
    height, width = before.full.shape[:2]
    if after.full.shape[:2] != (height, width):
        # Масштаб рахується до зміни розміру: потім size_px уже новий.
        sx = width / max(1, after.full.shape[1])
        sy = height / max(1, after.full.shape[0])
        after.full = cv2.resize(after.full, (width, height), interpolation=cv2.INTER_AREA)
        if after.vector is not None:
            after.vector = cv2.resize(after.vector, (width, height), interpolation=cv2.INTER_AREA)
        after.image_boxes = [
            (int(x * sx), int(y * sy), int(w * sx), int(h * sy)) for x, y, w, h in after.image_boxes
        ]
    if before.is_pdf and after.is_pdf and result.size_match:
        return
    warp = _ecc_shift(before.full, after.full)
    if warp is not None:
        after.full = cv2.warpAffine(after.full, warp, (width, height), borderMode=cv2.BORDER_REPLICATE)
        if after.vector is not None:
            after.vector = cv2.warpAffine(after.vector, warp, (width, height), borderMode=cv2.BORDER_REPLICATE)
        result.aligned = True
        result.notes.append("Новий макет зсунуто/повернуто, щоб накласти на оригінал.")


def _ecc_shift(reference: np.ndarray, moving: np.ndarray) -> np.ndarray | None:
    small = 1200 / max(reference.shape[:2])
    small = min(1.0, small)
    a = cv2.cvtColor(cv2.resize(reference, None, fx=small, fy=small), cv2.COLOR_BGR2GRAY).astype(np.float32)
    b = cv2.cvtColor(cv2.resize(moving, None, fx=small, fy=small), cv2.COLOR_BGR2GRAY).astype(np.float32)
    warp = np.eye(2, 3, dtype=np.float32)
    try:
        _cc, warp = cv2.findTransformECC(
            a, b, warp, cv2.MOTION_AFFINE, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-5), None, 5
        )
    except cv2.error:
        return None
    if np.allclose(warp, np.eye(2, 3), atol=1e-3):
        return None
    warp[:, 2] /= small
    return cv2.invertAffineTransform(warp)


def _color_diff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return cv2.absdiff(a, b).max(axis=2)


def _edges(image: np.ndarray) -> np.ndarray:
    """Контури за всіма каналами: світлий напис на кольоровому фоні теж дає контур."""
    edges = np.zeros(image.shape[:2], np.uint8)
    for channel in cv2.split(image):
        edges |= cv2.Canny(channel, 60, 160)
    return edges


def _shape_change(a: np.ndarray, b: np.ndarray, tolerance: int = 1) -> np.ndarray:
    """Пікселі, де контур є тільки в одному макеті (з допуском у tolerance пікселів)."""
    ea = _edges(a)
    eb = _edges(b)
    kernel = np.ones((2 * tolerance + 1, 2 * tolerance + 1), np.uint8)
    only_a = cv2.bitwise_and(ea, cv2.bitwise_not(cv2.dilate(eb, kernel)))
    only_b = cv2.bitwise_and(eb, cv2.bitwise_not(cv2.dilate(ea, kernel)))
    return cv2.bitwise_or(only_a, only_b)


INK_CONTRAST = 60  # наскільки піксель має відрізнятися від місцевого фону, щоб вважатися фарбою напису


def _ink(patch: np.ndarray, window: int) -> np.ndarray:
    """Фарба напису в ділянці: пікселі, помітно відмінні від місцевого фону (медіана вікна)."""
    window = max(3, window | 1)
    background = cv2.medianBlur(patch, window)
    return cv2.absdiff(patch, background).max(axis=2) > INK_CONTRAST


def _is_shape_change(
    a: np.ndarray, b: np.ndarray, box: tuple[int, int, int, int], dpi: float, min_pixels: int,
    tolerance: int = 1, thickness: float = 0.12,
) -> bool:
    """Чи змінилася сама фарба напису (з’явилась, зникла, стала товщою/тоншою), а не лише її колір.

    Зміна кольору — коли напис лишився на тому самому місці тієї самої форми.
    Стертий символ, зайва точка чи інший шрифт (жирний/звичайний) — зміна форми.
    """
    px_mm = dpi / 25.4
    pad = int(px_mm * 4)
    x, y, w, h = box
    height, width = a.shape[:2]
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(width, x + w + pad), min(height, y + h + pad)
    window = int(min(px_mm * 4, x1 - x0 - 1, y1 - y0 - 1))
    ia = _ink(a[y0:y1, x0:x1], window)
    ib = _ink(b[y0:y1, x0:x1], window)
    inner = np.zeros_like(ia)
    inner[y - y0:y - y0 + h, x - x0:x - x0 + w] = True
    ia &= inner
    ib &= inner
    kernel = np.ones((2 * tolerance + 1, 2 * tolerance + 1), np.uint8)
    only_a = ia & ~cv2.dilate(ib.astype(np.uint8), kernel).astype(bool)
    only_b = ib & ~cv2.dilate(ia.astype(np.uint8), kernel).astype(bool)
    if int(only_a.sum() + only_b.sum()) >= min_pixels:
        return True
    area_a, area_b = int(ia.sum()), int(ib.sum())
    if max(area_a, area_b) >= min_pixels and abs(area_a - area_b) > thickness * max(area_a, area_b):
        return True  # товщина штриха: жирний ↔ звичайний
    return False


def _match_colors(image: np.ndarray, reference: np.ndarray) -> np.ndarray:
    """Приводить кольори image до reference за гістограмою кожного каналу (зміна відтінку фону не заважає)."""
    out = np.empty_like(image)
    for channel in range(image.shape[2]):
        src = np.bincount(image[..., channel].ravel(), minlength=256).cumsum().astype(np.float64)
        ref = np.bincount(reference[..., channel].ravel(), minlength=256).cumsum().astype(np.float64)
        src /= src[-1]
        ref /= ref[-1]
        lut = np.clip(np.searchsorted(ref, src), 0, 255).astype(np.uint8)
        out[..., channel] = lut[image[..., channel]]
    return out


class _ColorMap:
    """Як змінились кольори по всій сторінці: колір оригінала → середній колір макета.

    Якщо фон став яскравішим чи всі лінії висічки стали темними, це правило
    пояснює зміну. Стерта точка чи зайвий штрих правилом не пояснюються:
    чорне на сторінці лишилось чорним, а тут стало кольором фону.
    """

    STEP = 8
    MIN_SAMPLES = 30

    def __init__(self, a: np.ndarray, b: np.ndarray) -> None:
        bins = 256 // self.STEP
        keys = self._keys(a).ravel()
        flat_b = b.reshape(-1, 3).astype(np.float64)
        size = bins ** 3
        self.counts = np.bincount(keys, minlength=size)
        sums = np.stack([np.bincount(keys, weights=flat_b[:, c], minlength=size) for c in range(3)], axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            self.mean = sums / self.counts[:, None]

    def _keys(self, image: np.ndarray) -> np.ndarray:
        q = (image // self.STEP).astype(np.int64)
        bins = 256 // self.STEP
        return (q[..., 0] * bins + q[..., 1]) * bins + q[..., 2]

    def unexplained(self, a_patch: np.ndarray, b_patch: np.ndarray, mask: np.ndarray) -> int:
        """Скільки змінених пікселів не пояснює загальна зміна кольорів сторінки."""
        keys = self._keys(a_patch)[mask]
        if keys.size == 0:
            return 0
        predicted = self.mean[keys]
        reliable = self.counts[keys] >= self.MIN_SAMPLES
        actual = b_patch[mask].astype(np.float64)
        off = np.abs(actual - predicted).max(axis=1) > COLOR_THRESHOLD
        return int(np.count_nonzero(off | ~reliable))


def _components(mask: np.ndarray, join_px: int, min_pixels: int, diff: np.ndarray | None = None) -> list[DiffRegion]:
    if not mask.any():
        return []
    grouped = cv2.dilate(mask, np.ones((join_px, join_px), np.uint8)) if join_px > 1 else mask
    count, labels, stats, _ = cv2.connectedComponentsWithStats((grouped > 0).astype(np.uint8), connectivity=8)
    regions: list[DiffRegion] = []
    hits = mask > 0
    for index in range(1, count):
        x, y, w, h, _area = stats[index]
        inside = (labels[y:y + h, x:x + w] == index) & hits[y:y + h, x:x + w]
        pixels = int(inside.sum())
        if pixels < min_pixels:
            continue
        strength = int(diff[y:y + h, x:x + w][inside].max()) if diff is not None and pixels else 0
        regions.append(DiffRegion("", (int(x), int(y), int(w), int(h)), pixels, strength))
    return regions


def _long_lines(mask: np.ndarray, dpi: float) -> np.ndarray:
    """Маска довгих тонких прямих (висічка, рамки), знайдених у масці змін.

    Пряма приймається, лише якщо вона тонка: товщина не більше 1 мм і в 15 разів
    менша за довжину. Штрих великої літери назви так не проходить.
    """
    px_mm = dpi / 25.4
    min_len = int(LINE_MIN_MM * px_mm)
    lines = cv2.HoughLinesP(
        mask, 1, np.pi / 360, threshold=max(30, min_len // 3), minLineLength=min_len, maxLineGap=int(2 * px_mm)
    )
    out = np.zeros_like(mask)
    if lines is None:
        return out
    band = max(3, int(round(px_mm * 0.5)))
    probe = np.zeros_like(mask)
    hits = mask > 0
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
        length = float(np.hypot(x2 - x1, y2 - y1))
        if length < min_len:
            continue
        probe[:] = 0
        cv2.line(probe, (int(x1), int(y1)), (int(x2), int(y2)), 255, band * 2 + 1)
        thickness = float(np.count_nonzero(hits & (probe > 0))) / length
        if thickness > min(px_mm * 1.0, length / 15.0):
            continue
        cv2.line(out, (int(x1), int(y1)), (int(x2), int(y2)), 255, band)
    return out


def _inside_boxes(shape, boxes) -> np.ndarray:
    mask = np.zeros(shape[:2], np.uint8)
    for x, y, w, h in boxes:
        mask[y:y + h, x:x + w] = 255
    return mask


def _mode_rgb(image: np.ndarray, mask: np.ndarray) -> tuple[int, int, int]:
    pixels = image[mask > 0]
    if pixels.size == 0:
        return (0, 0, 0)
    quant = (pixels // 4).astype(np.int32)
    keys = quant[:, 0] * 4096 + quant[:, 1] * 64 + quant[:, 2]
    values, counts = np.unique(keys, return_counts=True)
    key = int(values[np.argmax(counts)])
    b, g, r = (key // 4096) * 4 + 2, ((key // 64) % 64) * 4 + 2, (key % 64) * 4 + 2
    return (min(r, 255), min(g, 255), min(b, 255))


def _classify(before: LayoutRender, after: LayoutRender, result: LayoutComparison) -> None:
    dpi = before.dpi
    page_px = before.full.shape[0] * before.full.shape[1]
    min_shape = max(3, int(round(MIN_SHAPE_MM2 * (dpi / 25.4) ** 2)))
    join = max(3, int(dpi / 25.4 * 1.5))  # плями ближче 1,5 мм — одна зміна
    full_diff = _color_diff(before.full, after.full)

    if result.layers_separated:
        a, b = before.vector, after.vector
    else:
        a, b = before.full, after.full
    diff = _color_diff(a, b)
    changed = (diff > COLOR_THRESHOLD).astype(np.uint8) * 255
    colors = _ColorMap(a, b)

    # Два растри (JPG, скан) мають різне згладжування й різкість: на краях штрихів колір «пливе» на
    # 1–2 пікселі, хоча напис той самий. Для них зміна кольору рахується лише всередині штрихів і фону,
    # а зміну форми ловить порівняння контурів із допуском.
    raster = not result.layers_separated
    tolerance = max(1, int(round(dpi / 150))) if raster else 1
    edge_zone = None
    # Найменша зміна фарби для растрів більша: шум JPEG і згладжування дають окремі пікселі.
    raster_min = max(min_shape, int(round(RASTER_MIN_SHAPE_MM2 * (dpi / 25.4) ** 2)))
    if raster:
        edge_zone = cv2.dilate(cv2.bitwise_or(_edges(a), _edges(b)), np.ones((2 * tolerance + 1,) * 2, np.uint8))

    # Для текстових перевірок новий растр приводиться до кольорів оригінала (зміна відтінку фону окремо).
    text_b = _match_colors(b, a) if raster else b

    def is_text(region: DiffRegion) -> bool:
        x, y, w, h = region.box
        least = raster_min if raster else min_shape
        moved = cv2.countNonZero(shape[y:y + h, x:x + w])
        if moved >= least:
            return True
        hits = changed[y:y + h, x:x + w] > 0
        if edge_zone is not None:
            hits &= edge_zone[y:y + h, x:x + w] == 0
        if colors.unexplained(a[y:y + h, x:x + w], b[y:y + h, x:x + w], hits) >= least:
            return True
        if raster:
            return _is_shape_change(a, text_b, region.box, dpi, raster_min, tolerance, RASTER_THICKNESS)
        return _is_shape_change(a, b, region.box, dpi, min_shape)

    # Зміна форми рахується лише там, де й колір змінився помітно. Слабкий узор, що
    # «зник» через зміну відтінку, не є зміною тексту: читабельний напис дає різницю > 40.
    shape = cv2.bitwise_and(_shape_change(a, b, tolerance), cv2.dilate(changed, np.ones((3, 3), np.uint8)))

    # Відтінок: слабка, але широка зміна (фон став яскравішим).
    tone_mask = ((diff > TONE_THRESHOLD) & (diff <= COLOR_THRESHOLD)).astype(np.uint8)
    tone_share = float(tone_mask.sum()) / page_px
    if tone_share > 0.02:
        result.tone = ToneChange(
            share=round(tone_share, 3),
            before=_mode_rgb(a, tone_mask),
            after=_mode_rgb(b, tone_mask),
            delta=int(np.percentile(diff[tone_mask > 0], 90)),
        )

    # Висічка й рамки: довгі прямі серед змін.
    lines = _long_lines(cv2.bitwise_or(changed, shape), dpi)
    line_zone = cv2.dilate(lines, np.ones((5, 5), np.uint8))
    for region in _components(cv2.bitwise_and(cv2.bitwise_or(changed, shape), line_zone), join, min_shape, diff):
        x, y, w, h = region.box
        moved = cv2.countNonZero(cv2.bitwise_and(shape[y:y + h, x:x + w], line_zone[y:y + h, x:x + w]))
        region.kind = "line" if moved > region.pixels * 0.25 and moved > 50 else "line_color"
        result.line_regions.append(region)
    off_lines = cv2.bitwise_not(line_zone)
    explained = cv2.bitwise_or(changed, shape)  # усе, що пояснює вектор, разом із лініями
    changed = cv2.bitwise_and(changed, off_lines)
    shape = cv2.bitwise_and(shape, off_lines)

    if result.layers_separated:
        # Растр має м’який край (згладжування, тінь): місце фото трохи ширше за рамку.
        photo_zone = cv2.dilate(_inside_boxes(a.shape, before.image_boxes + after.image_boxes),
                                np.ones((join * 2 + 1, join * 2 + 1), np.uint8))
        # Вектор під фото, якого в друці не видно: у повному рендері різниці немає.
        visible = (full_diff > COLOR_THRESHOLD).astype(np.uint8) * 255
        visible_near = cv2.dilate(visible, np.ones((join, join), np.uint8))
        for region in _components(cv2.bitwise_or(changed, shape), join, min_shape, diff):
            x, y, w, h = region.box
            in_photo = cv2.countNonZero(photo_zone[y:y + h, x:x + w]) >= w * h * 0.9
            seen = cv2.countNonZero(visible_near[y:y + h, x:x + w]) > 0
            if in_photo and not seen:
                region.kind = "hidden"
                result.hidden_regions.append(region)
                continue
            if is_text(region):
                region.kind = "text"
                result.text_regions.append(region)
            else:
                region.kind = "color"
                result.color_regions.append(region)
        # Фото: зміни повного рендера всередині місць фото, які не пояснює вектор.
        vector_zone = cv2.dilate(explained, np.ones((join, join), np.uint8))
        photo_changes = cv2.bitwise_and(visible, cv2.bitwise_not(vector_zone))
        in_photos = cv2.bitwise_and(photo_changes, photo_zone)
        photo_area = max(1, cv2.countNonZero(photo_zone))
        if cv2.countNonZero(in_photos) > max(200, photo_area * 0.002):
            result.images_changed = True
            for region in _components(in_photos, join * 4, min_shape * 20, full_diff):
                region.kind = "image"
                result.image_regions.append(region)
        if result.images_before != result.images_after:
            result.images_changed = True
        outside = cv2.bitwise_and(photo_changes, cv2.bitwise_not(photo_zone))
        for region in _components(outside, join, min_shape * 4, full_diff):
            region.kind = "other"
            result.other_regions.append(region)
        # Масові розбіжності (інший експорт, зсув усього макета): строгий прохід лише додав би шуму.
        if (
            before.is_pdf
            and after.is_pdf
            and result.size_match
            and not result.aligned
            and len(result.text_regions) <= STRICT_SKIP_ABOVE
        ):
            _strict_pass(before, after, result, diff, shape, off_lines, photo_zone, colors)
    else:
        # Растр: великі текстурні плями — фото, решта — можливий текст.
        # Пляма понад RASTER_GRAPHIC_MM в обидва боки — графіка (візерунок, малюнок, фото), а не слово:
        # на двох растрах різна якість візерунка дає такі плями, а змінене слово чи число — менші.
        graphic_px = RASTER_GRAPHIC_MM * dpi / 25.4
        spots = cv2.bitwise_or(changed, shape)
        for region in _components(spots, join, min_shape, diff):
            x, y, w, h = region.box
            if (w * h > page_px * 0.01 and region.pixels > page_px * 0.002) or min(w, h) > graphic_px:
                region.kind = "image"
                result.images_changed = True
                result.image_regions.append(region)
                continue
            if is_text(region):
                region.kind = "text"
                result.text_regions.append(region)
            else:
                region.kind = "color"
                result.color_regions.append(region)
    _merge_image_boxes(result)


def _strict_pass(before, after, result, diff, shape, off_lines, photo_zone, colors) -> None:
    """Другий прохід STRICT_DPI по дрібних і слабких місцях, яких 300 dpi не довів до порогу.

    Кандидати: плями зі слабкою різницею (стерта частинка букви, крихітна точка) і місця,
    які перший прохід вважав зміною кольору. Кожне місце перемальовується з векторного
    шару обох PDF у 600 dpi; зміна форми там — це зміна тексту.
    """
    from label_audit.pdf_layers import render_vector_crops

    dpi = before.dpi
    px_mm = dpi / 25.4
    join = max(3, int(px_mm * 1.0))
    weak = ((diff > STRICT_WEAK).astype(np.uint8) * 255) | shape
    weak = cv2.bitwise_and(weak, off_lines)
    weak = cv2.bitwise_and(weak, cv2.bitwise_not(photo_zone))
    known = _inside_boxes(diff.shape, [region.box for region in result.text_regions])
    weak = cv2.bitwise_and(weak, cv2.bitwise_not(known))
    limit = px_mm * STRICT_MAX_MM
    places = [
        region for region in _components(weak, join, 1, diff)
        if region.box[2] <= limit and region.box[3] <= limit
    ]
    places.extend(result.color_regions)
    if not places:
        return
    places.sort(key=lambda region: -(region.strength * region.pixels))
    places = places[:STRICT_MAX_PLACES]
    pad = int(px_mm * 1.0)
    height, width = diff.shape[:2]
    boxes = []
    for region in places:
        x, y, w, h = region.box
        x0, y0 = max(0, x - pad), max(0, y - pad)
        boxes.append((x0, y0, min(width, x + w + pad) - x0, min(height, y + h + pad) - y0))
    crops_a = render_vector_crops(before.path, boxes, dpi, STRICT_DPI)
    crops_b = render_vector_crops(after.path, boxes, dpi, STRICT_DPI)
    min_shape = max(4, int(round(STRICT_MIN_MM2 * (STRICT_DPI / 25.4) ** 2)))
    result.strict_checked = len(places)
    promoted: list[DiffRegion] = []
    for region, box, ca, cb in zip(places, boxes, crops_a, crops_b):
        if ca is None or cb is None:
            continue
        if ca.shape != cb.shape:
            h_min, w_min = min(ca.shape[0], cb.shape[0]), min(ca.shape[1], cb.shape[1])
            ca, cb = ca[:h_min, :w_min], cb[:h_min, :w_min]
        local = _color_diff(ca, cb)
        changed = (local > COLOR_THRESHOLD).astype(np.uint8) * 255
        if cv2.countNonZero(changed) < min_shape:
            continue
        moved = cv2.bitwise_and(_shape_change(ca, cb, 2), cv2.dilate(changed, np.ones((3, 3), np.uint8)))
        hits = changed > 0
        is_text = (
            cv2.countNonZero(moved) >= min_shape
            or colors.unexplained(ca, cb, hits) >= min_shape
            or _is_shape_change(ca, cb, (0, 0, ca.shape[1], ca.shape[0]), STRICT_DPI, min_shape)
        )
        if not is_text:
            continue
        promoted.append(region)
        result.text_regions.append(DiffRegion("text", region.box, max(region.pixels, 1), int(local.max())))
    if promoted:
        result.color_regions = [region for region in result.color_regions if region not in promoted]
        result.strict_found = len(promoted)
        result.notes.append(
            f"Строгий прохід {int(STRICT_DPI)} dpi: перевірено {result.strict_checked} дрібних місць, "
            f"знайдено змін тексту: {len(promoted)}."
        )
    log.info("Строгий прохід: місць %s, змін тексту %s", result.strict_checked, len(promoted))


def _merge_image_boxes(result: LayoutComparison) -> None:
    """Перекриті рамки фото зливаються в одну: у протоколі — одне «було/стало» на фото."""
    boxes = [r for r in result.image_regions]
    merged = True
    while merged and len(boxes) > 1:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                ax, ay, aw, ah = boxes[i].box
                bx, by, bw, bh = boxes[j].box
                if ax <= bx + bw and bx <= ax + aw and ay <= by + bh and by <= ay + ah:
                    x0, y0 = min(ax, bx), min(ay, by)
                    x1, y1 = max(ax + aw, bx + bw), max(ay + ah, by + bh)
                    boxes[i] = DiffRegion("image", (x0, y0, x1 - x0, y1 - y0), boxes[i].pixels + boxes[j].pixels,
                                          max(boxes[i].strength, boxes[j].strength))
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    result.image_regions = boxes


def summary_lines(result: LayoutComparison) -> list[tuple[str, str, str]]:
    """Рядки висновку: (стан ok|bad|warn|info, заголовок, пояснення). Кожен пункт — окремим рядком."""
    lines: list[tuple[str, str, str]] = []
    if result.text_ok:
        lines.append(("ok", "Текст і символи: збігаються на 100%", "Жодної зміни форми літер, цифр чи знаків."))
    else:
        lines.append(("bad", f"Текст і символи: розбіжностей {len(result.text_regions)}",
                      "Місця позначено червоними рамками. Перевірте кожне."))
    if result.images_changed:
        detail = "Фото чи растрові елементи на оригіналі й макеті відрізняються."
        if result.images_before != result.images_after:
            detail += f" Растрових об’єктів: {result.images_before} → {result.images_after}."
        lines.append(("warn", "Зображення: РІЗНІ на оригіналі й макеті", detail + " Див. «було / стало»."))
    else:
        lines.append(("ok", "Зображення: однакові", ""))
    if result.tone is not None:
        t = result.tone
        lines.append(("warn", "Відтінок фону/кольору: змінено",
                      f"RGB {t.before} → {t.after}, різниця до {t.delta} з 255, площа {t.share:.0%} сторінки."))
    else:
        lines.append(("ok", "Відтінок фону: без змін", ""))
    if result.color_regions:
        lines.append(("warn", f"Колір елементів: змінено ({len(result.color_regions)})",
                      "Форма та сама, інший колір (напис, плашка, лінія). Позначено жовтим."))
    shaped = [r for r in result.line_regions if r.kind == "line"]
    colored = [r for r in result.line_regions if r.kind == "line_color"]
    if shaped:
        lines.append(("warn", "Лінії висічки/рамки: змінено", f"Колір, положення чи порядок шарів. Ділянок: {len(shaped)}."))
    if colored:
        lines.append(("warn", "Лінії висічки/рамки: змінено колір", f"Ділянок: {len(colored)}. Форма та сама."))
    if not result.line_regions:
        lines.append(("ok", "Лінії висічки/рамки: без змін", ""))
    before = ", ".join(f"{b.code}{'' if b.valid else ' (контрольна цифра НЕ сходиться)'}" for b in result.barcodes_before) or "немає"
    after = ", ".join(f"{b.code}{'' if b.valid else ' (контрольна цифра НЕ сходиться)'}" for b in result.barcodes_after) or "немає"
    if result.barcodes_before or result.barcodes_after:
        state = "ok" if result.barcodes_ok else "bad"
        title = "Штрихкод: збігається, контрольна цифра вірна" if result.barcodes_ok else "Штрихкод: РОЗБІЖНІСТЬ"
        lines.append((state, title, f"Оригінал: {before}. Макет: {after}."))
    if result.size_match:
        lines.append(("ok", "Розмір сторінки: однаковий", "{:.1f} × {:.1f} мм".format(*result.original_size_mm)))
    else:
        lines.append(("warn", "Розмір сторінки: РІЗНИЙ",
                      "{:.1f}×{:.1f} мм → {:.1f}×{:.1f} мм".format(*result.original_size_mm, *result.layout_size_mm)))
    if result.hidden_regions:
        lines.append(("info", f"Під фото є невидимі відмінності ({len(result.hidden_regions)})",
                      "У друці їх не видно: вектор закритий зображенням."))
    if result.other_regions:
        lines.append(("warn", f"Інші відмінності ({len(result.other_regions)})",
                      "Зміни поза текстом і фото (прозорість, накладання). Позначено синім."))
    return lines
