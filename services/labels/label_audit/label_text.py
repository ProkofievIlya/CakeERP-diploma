"""Увесь текст макета блоками — для перекладу.

Порядок:
1. PDF з живим текстом — текст береться з PDF без розпізнавання.
2. Текст у кривих чи растр — макет рендериться (для PDF без фото), знаходяться
   таблиці з лініями і текстові блоки; кожен блок читається окремо і в тому
   положенні, в якому він читається найкраще (0°, 180°, 90°, 270°).
3. Мова визначається автоматично за частими словами, якщо її не задано.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np

from label_audit.pdf_layers import load_layout, text_layer

log = logging.getLogger("label_audit.label_text")

Progress = Callable[[float, str], None]

# Мова: (код Tesseract, код перекладу, назва українською).
LANGUAGES: dict[str, tuple[str, str]] = {
    "de": ("deu", "Німецька"),
    "pl": ("pol", "Польська"),
    "en": ("eng", "Англійська"),
    "fr": ("fra", "Французька"),
    "it": ("ita", "Італійська"),
    "es": ("spa", "Іспанська"),
    "nl": ("nld", "Нідерландська"),
    "pt": ("por", "Португальська"),
    "tr": ("tur", "Турецька"),
    "cs": ("ces", "Чеська"),
    "sk": ("slk", "Словацька"),
    "ro": ("ron", "Румунська"),
    "hu": ("hun", "Угорська"),
    "bg": ("bul", "Болгарська"),
    "lt": ("lit", "Литовська"),
    "lv": ("lav", "Латиська"),
    "et": ("est", "Естонська"),
    "ru": ("rus", "Російська"),
    "ka": ("kat", "Грузинська"),
    "uk": ("ukr", "Українська"),
}

_STOPWORDS: dict[str, set[str]] = {
    "de": {"und", "der", "die", "das", "mit", "von", "in", "zu", "den", "des", "ist", "kann", "enthalten", "zutaten",
           "zucker", "nach", "dem", "im", "bei", "aus", "nicht", "spuren", "pro", "davon", "eine", "ein", "für", "auf"},
    "pl": {"i", "w", "z", "na", "do", "nie", "się", "jest", "może", "zawierać", "składniki", "cukier", "oraz", "od",
           "po", "przechowywać", "temperaturze", "wartość", "odżywcza", "tłuszcz", "białko", "sól", "masa", "netto"},
    "en": {"the", "and", "of", "with", "in", "to", "may", "contain", "ingredients", "sugar", "store", "for", "per",
           "which", "salt", "fat", "protein", "best", "before", "from", "or", "not", "after"},
    "fr": {"et", "de", "la", "le", "les", "des", "du", "avec", "peut", "contenir", "ingrédients", "sucre", "à", "en",
           "pour", "dont", "sel", "matières", "grasses", "conserver", "après", "traces"},
    "it": {"e", "di", "la", "il", "con", "del", "della", "può", "contenere", "ingredienti", "zucchero", "per", "da",
           "conservare", "sale", "grassi", "proteine", "tracce", "dopo", "in"},
    "es": {"y", "de", "la", "el", "con", "del", "los", "las", "puede", "contener", "ingredientes", "azúcar", "para",
           "en", "sal", "grasas", "proteínas", "trazas", "conservar", "después"},
    "nl": {"en", "de", "het", "van", "met", "een", "kan", "bevatten", "ingrediënten", "suiker", "voor", "in", "zout",
           "vetten", "eiwitten", "sporen", "bewaren", "na", "niet"},
    "pt": {"e", "de", "da", "do", "com", "pode", "conter", "ingredientes", "açúcar", "para", "em", "sal", "gorduras",
           "proteínas", "vestígios", "conservar", "após", "não"},
    "tr": {"ve", "ile", "bir", "için", "içindekiler", "şeker", "tuz", "yağ", "protein", "içerebilir", "saklayınız",
           "olarak", "gram", "enerji"},
    "cs": {"a", "v", "s", "na", "je", "může", "obsahovat", "složení", "cukr", "sůl", "tuky", "bílkoviny", "skladujte",
           "po", "při", "stopy"},
    "ro": {"și", "de", "cu", "în", "la", "poate", "conține", "ingrediente", "zahăr", "sare", "grăsimi", "proteine",
           "pentru", "urme", "păstrați"},
    "lt": {"ir", "su", "be", "gali", "būti", "sudėtis", "sudedamosios", "dalys", "cukrus", "druska", "riebalai",
           "baltymai", "laikyti", "pėdsakų", "iki", "po", "nuo", "yra", "kurių", "temperatūroje", "geriausias", "maistinė"},
    "lv": {"un", "ar", "var", "saturēt", "sastāvs", "sastāvdaļas", "cukurs", "sāls", "tauki", "olbaltumvielas",
           "uzglabāt", "pēdas", "līdz", "pēc", "no", "ir", "temperatūrā", "ieteicams", "uzturvērtība", "kuri"},
    "et": {"ja", "koos", "võib", "sisaldada", "koostis", "koostisosad", "suhkur", "sool", "rasv", "valgud", "säilitada",
           "jälgi", "kuni", "pärast", "on", "temperatuuril", "toiteväärtus", "parim", "millest"},
    "hu": {"és", "a", "az", "egy", "tartalmazhat", "összetevők", "cukor", "só", "zsír", "fehérje", "tárolandó",
           "nyomokban", "után"},
}

SECTION_KEYS: list[tuple[str, tuple[str, ...]]] = [
    ("nutrition", ("nährwert", "wartość odżywcza", "wartosc odzywcza", "nutrition", "valeurs nutritionnelles",
                   "valori nutrizionali", "información nutricional", "voedingswaarde", "поживна", "пищевая ценность",
                   "energie", "energy", "energia", "kcal", "maistinė vertė", "uzturvērtība", "toiteväärtus",
                   "კვებითი ღირებულება", "энергетическая ценность")),
    ("ingredients", ("zutaten", "składniki", "skladniki", "ingredients", "ingrédients", "ingredienti", "ingredientes",
                     "ingrediënten", "içindekiler", "složení", "склад:", "состав:", "sudėtis", "sudedamosios dalys",
                     "sastāvs", "sastāvdaļas", "koostis", "koostisosad", "შემადგენლობა")),
    ("allergens", ("spuren", "może zawierać", "moze zawierac", "may contain", "traces", "tracce", "trazas", "sporen",
                   "може містити", "может содержать", "allergen", "gali būti", "gali turėti", "var saturēt",
                   "võib sisaldada", "შეიძლება შეიცავდეს")),
    ("storage", ("aufbewahren", "lagern", "kühlschrank", "auftauen", "einfrieren", "haltbar", "przechowywać",
                 "rozmrażać", "store", "keep", "conserver", "conservare", "conservar", "bewaren", "зберігати",
                 "хранить", "°c", "mindestens", "best before", "najlepiej spożyć", "laikyti", "uzglabāt", "säilitada",
                 "შეინახეთ", "годен до", "tinka vartoti", "ieteicams līdz", "parim enne")),
    ("producer", ("importeur", "importer", "hersteller", "hergestellt", "producent", "wyprodukowano", "manufacturer",
                  "produced", "made in", "gmbh", "sp. z o.o", "www.", "виробник", "импортер", "fabriqué", "prodotto",
                  "gamintojas", "importuotojas", "ražotājs", "importētājs", "tootja", "maaletooja", "производитель",
                  "изготовитель", "მწარმოებელი", "იმპორტიორი")),
]
SECTION_TITLES = {
    "name": "Назва / опис",
    "ingredients": "Склад",
    "allergens": "Алергени",
    "nutrition": "Поживна цінність",
    "storage": "Зберігання",
    "producer": "Виробник / імпортер",
    "weight": "Маса",
    "other": "Текст",
}


@dataclass
class TextBlock:
    text: str
    section: str = "other"
    box: tuple[int, int, int, int] = (0, 0, 0, 0)
    turns: int = 0  # поворот, у якому блок прочитано (чверті за годинниковою)
    confidence: float = 100.0
    table: list[list[str]] | None = None  # рядки таблиці (клітинки)


@dataclass
class LabelText:
    path: str
    language: str  # двобуквений код
    source: str  # "pdf-text" або "ocr"
    blocks: list[TextBlock] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def language_name(self) -> str:
        return LANGUAGES.get(self.language, ("", self.language))[1]


# ------------------------------------------------------------------ мова


def _english_evidence(text: str) -> bool:
    """Чи є в пробному тексті справжні англійські слова (а не латиниця-двійник кирилиці)."""
    words = re.findall(r"[a-z]+", text.casefold())
    hits = sum(1 for w in words if w in _STOPWORDS["en"])
    return hits >= 2 or bool(words and hits / len(words) > 0.08)


def detect_language(text: str, allowed: set[str] | None = None) -> str:
    """Мова за частими словами й характерними літерами. За замовчуванням — англійська."""
    words = re.findall(r"[^\W\d_]+", text.casefold())
    if not words:
        return "en"
    georgian = sum(1 for w in words if re.search(r"[\u10a0-\u10ff]", w))
    if georgian > len(words) * 0.3:
        return "ka"
    cyr = sum(1 for w in words if re.search(r"[а-яіїєґё]", w))
    if cyr > len(words) * 0.4:
        letters = "".join(words)
        if re.search(r"[іїєґ]", letters):
            return "uk"
        if re.search(r"[ыэё]", letters):
            return "ru"
        if "ъ" in letters:
            return "bg"
        return "ru"
    scores: dict[str, float] = {}
    for code, stop in _STOPWORDS.items():
        if allowed is not None and code not in allowed:
            continue
        scores[code] = sum(1 for w in words if w in stop) / len(words)
    hints = {"de": "äöüß", "pl": "ąćęłńśźż", "fr": "éèêàçœ", "es": "ñ¿¡", "pt": "ãõç", "tr": "ğşıİ", "cs": "ěřůč",
             "ro": "ăâîșț", "hu": "őű", "lt": "ėįųū", "lv": "āēģīķļņ", "et": "õ"}
    joined = "".join(words)
    for code, chars in hints.items():
        if code in scores:
            scores[code] += 0.02 * sum(joined.count(c) for c in chars) / max(1, len(words)) * 10
    if not scores:
        return "en"
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "en"


def _ocr_dirs() -> list[str]:
    """Папки моделей: точні (якщо є) і стандартні, що йдуть із програмою."""
    from label_audit.ocr_engine import tessdata_dir
    from label_audit.paths import package_file

    dirs = []
    try:
        dirs.append(tessdata_dir())
    except Exception:
        pass
    standard = package_file("tessdata")
    if os.path.isdir(standard) and standard not in dirs:
        dirs.append(standard)
    return dirs


def ocr_dir_for(languages: str) -> str:
    """Перша папка, де є всі потрібні мови (точні моделі є лише для ukr/rus/eng)."""
    codes = [code for code in languages.split("+") if code]
    from label_audit.winpath import ascii_dir  # Tesseract не відкриває шляхів із кирилицею

    for folder in _ocr_dirs():
        if all(os.path.isfile(os.path.join(folder, f"{code}.traineddata")) for code in codes):
            return ascii_dir(folder)
    dirs = _ocr_dirs()
    return ascii_dir(dirs[0]) if dirs else ""


def available_ocr_languages() -> set[str]:
    found = set()
    for folder in _ocr_dirs():
        for code, (tess, _name) in LANGUAGES.items():
            if os.path.isfile(os.path.join(folder, f"{tess}.traineddata")):
                found.add(code)
    return found


# ------------------------------------------------------------- розбір тексту


def classify_section(text: str) -> str:
    low = text.casefold()
    for section, keys in SECTION_KEYS:
        if any(key in low for key in keys):
            return section
    if re.fullmatch(r"\s*\d+[.,]?\d*\s*(g|kg|ml|l|г|кг|мл|л)\b.*", low) and len(low) < 40:
        return "weight"
    return "other"


def join_lines(lines: list[str]) -> str:
    """Рядки абзацу в один текст: перенос «Sonnenblu-/menöl» склеюється."""
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if out.endswith("-") and len(out) > 1 and out[-2].isalpha() and line[:1].islower():
            out = out[:-1] + line
        elif out.endswith("-") and len(out) > 1 and out[-2].isupper() and line[:1].isupper() and line.split()[0].isupper():
            # «HÜHNER-FLÜSSIG-» + «VOLLEI»: перенос у слові великими літерами.
            out = out[:-1] + line
        elif out:
            out += " " + line
        else:
            out = line
    return out


# Слово із самих «рамкових» знаків — слід лінії чи узору, а не текст. Розділові знаки лишаються.
_JUNK = re.compile(r"^[|©®¦~`^_=<>\\{}§¬‚„“”‘’•·■□▪︎]+$")


def clean_ocr(text: str, nutrition: bool = False) -> str:
    """Сміття від рамок і узорів геть; «52 9» у числах таблиці — це «52 g»."""
    tokens = [t for t in text.split() if not _JUNK.match(t)]
    text = " ".join(tokens)
    text = re.sub(r"\s+([,.;:)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    if nutrition:
        text = nutrition_units(text)
    text = re.sub(r"\b(\d{2,4})\s9$", r"\1 g", text)
    return text.strip()


_ENERGY = re.compile(r"kj|kcal|energ|енерг|wartość energetyczna", re.IGNORECASE)


def nutrition_units(text: str) -> str:
    """Одиниця «g» у клітинці таблиці, яку розпізнавання прочитало як «9».

    На етикетці кожне значення маси надруковане з «g». Якщо прочитано число без
    одиниці, що закінчується на 9, — ця 9 і є «g» («5,39» → «5,3 g»). Якщо число
    більше 100 г (на 100 г продукту так не буває) і після нього «g», то «g»
    прочитано двічі: «229 g» → «22 g».
    """
    text = re.sub(r"\b(\d+(?:[.,]\d+)?)\s9\b", r"\1 g", text)
    text = re.sub(r"\b(\d+(?:[.,]\d+)?)g\b", r"\1 g", text)
    if _ENERGY.search(text):
        return text

    def fix(match: re.Match) -> str:
        number, unit = match.group(1), match.group(2)
        value = float(number.replace(",", "."))
        if unit and value > 100 and number.endswith("9"):
            return number[:-1] + " g"
        if not unit and number.endswith("9") and len(number) >= 2:
            return number[:-1].rstrip(",.") + " g"
        return match.group(0)

    return re.sub(r"(\d+(?:[.,]\d+)?)(\s?g\b)?(?=\s*(?:\[\?\])?\s*$|\s*\|)", fix, text)


# ------------------------------------------------------------- розпізнавання


def _tsv(image: np.ndarray, languages: str, psm: int) -> list[dict]:
    from label_audit.ocr_engine import _tesseract_tsv, find_tesseract

    return _tesseract_tsv(image, languages, find_tesseract(), ocr_dir_for(languages), psm)


def _rotate(image: np.ndarray, turns: int) -> np.ndarray:
    turns %= 4
    if turns == 0:
        return image
    codes = {1: cv2.ROTATE_90_CLOCKWISE, 2: cv2.ROTATE_180, 3: cv2.ROTATE_90_COUNTERCLOCKWISE}
    return cv2.rotate(image, codes[turns])


def _lines_from_rows(rows: list[dict], min_conf: float = 40.0) -> list[str]:
    """Слова в рядки за положенням на сторінці (не за номером рядка Tesseract:
    у сусідніх колонках він однаковий і рядки змішуються)."""
    words = [row for row in rows if row["conf"] >= min_conf and row["text"].strip()]
    words.sort(key=lambda w: (w["box"][1] + w["box"][3] / 2, w["box"][0]))
    lines: list[list[dict]] = []
    for word in words:
        x, y, w, h = word["box"]
        center = y + h / 2
        placed = False
        for line in reversed(lines[-4:]):
            top = min(item["box"][1] for item in line)
            bottom = max(item["box"][1] + item["box"][3] for item in line)
            same_key = any(item.get("line") == word.get("line") for item in line)
            if top - h * 0.1 <= center <= bottom + h * 0.1 and (same_key or abs(center - (top + bottom) / 2) < h * 0.35):
                line.append(word)
                placed = True
                break
        if not placed:
            lines.append([word])
    out = []
    for line in sorted(lines, key=lambda items: min(i["box"][1] for i in items)):
        line.sort(key=lambda item: item["box"][0])
        out.append(" ".join(item["text"] for item in line))
    return out


def _score(rows: list[dict]) -> tuple[float, float]:
    """Оцінка читання: сума впевненості на довжину осмислених слів і середня впевненість."""
    good = [r for r in rows if re.search(r"[^\W\d_]{2,}|\d", r["text"])]
    if not good:
        return 0.0, 0.0
    total = sum(r["conf"] * len(r["text"]) for r in good if r["conf"] > 30)
    mean = sum(r["conf"] for r in good) / len(good)
    return total, mean


def read_block(image: np.ndarray, languages: str, tall: bool) -> tuple[list[str], int, float]:
    """Блок у найкращому положенні: рядки, поворот, середня впевненість."""
    best: tuple[float, list[dict], int, float] = (0.0, [], 0, 0.0)
    turns_list = (1, 3, 0, 2) if tall else (0, 2)
    for turns in turns_list:
        rows = _tsv(_rotate(image, turns), languages, 6)
        total, mean = _score(rows)
        if total > best[0]:
            best = (total, rows, turns, mean)
        if mean >= 88 and total > 0:
            break  # упевнене читання — інші повороти не потрібні
    return _lines_from_rows(best[1]), best[2], best[3]


def _ink_mask(image: np.ndarray, px_mm: float) -> np.ndarray:
    window = max(15, int(px_mm * 3) | 1)
    background = cv2.medianBlur(image, window)
    return (cv2.absdiff(image, background).max(axis=2) > 45).astype(np.uint8) * 255


def _line_masks(ink: np.ndarray, px_mm: float) -> tuple[np.ndarray, np.ndarray]:
    length = max(15, int(px_mm * 8))
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (length, 1)))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, length)))
    return horizontal, vertical


def _positions(profile: np.ndarray, min_value: int) -> list[int]:
    """Центри смуг профілю, де значення вище порогу (лінії таблиці)."""
    marks = []
    inside = False
    start = 0
    for index, value in enumerate(profile):
        if value >= min_value and not inside:
            inside, start = True, index
        elif value < min_value and inside:
            inside = False
            marks.append((start + index - 1) // 2)
    if inside:
        marks.append((start + len(profile) - 1) // 2)
    return marks


def find_tables(ink: np.ndarray, px_mm: float) -> list[tuple[tuple[int, int, int, int], list[int], list[int]]]:
    """Таблиці з лініями: (рамка, y рядкових ліній, x стовпцевих ліній)."""
    horizontal, vertical = _line_masks(ink, px_mm)
    grid = cv2.dilate(cv2.bitwise_or(horizontal, vertical), np.ones((3, 3), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(grid, connectivity=8)
    tables = []
    for index in range(1, count):
        x, y, w, h, _area = stats[index]
        if w < px_mm * 25 or h < px_mm * 8:
            continue
        h_part = horizontal[y:y + h, x:x + w]
        v_part = vertical[y:y + h, x:x + w]
        rows = _positions((h_part > 0).sum(axis=1), int(w * 0.5))
        cols = _positions((v_part > 0).sum(axis=0), int(h * 0.5))
        heights = np.diff(rows) if len(rows) >= 2 else np.array([h])
        if len(rows) >= 3 and len(cols) >= 2 and heights.max() <= px_mm * 12:
            tables.append(((int(x), int(y), int(w), int(h)), [y + r for r in rows], [x + c for c in cols]))
    return tables


def _numbers(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\d+(?:[.,]\d+)?", text))


def read_cell(crop: np.ndarray, languages: str) -> tuple[str, bool]:
    """Клітинка таблиці: три незалежні прочитання, числа — за більшістю.

    Повертає текст і ознаку «прочитання не зійшлися» (клітинку треба звірити очима).
    """
    base = languages.split("+")[0]
    mixed = languages if "+" in languages else f"{base}+eng"
    padded = cv2.copyMakeBorder(crop, 12, 12, 12, 12, cv2.BORDER_REPLICATE)
    big = cv2.resize(padded, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    readings = []
    for image, langs in ((padded, mixed), (big, mixed), (big, base)):
        text = clean_ocr(" ".join(_lines_from_rows(_tsv(image, langs, 7))), nutrition=True)
        readings.append(text)
    votes: dict[tuple[str, ...], int] = {}
    for text in readings:
        votes[_numbers(text)] = votes.get(_numbers(text), 0) + 1
    signature, count = max(votes.items(), key=lambda item: item[1])
    agreeing = [t for t in readings if _numbers(t) == signature and t]
    if not agreeing:
        return "", True
    # Серед згодних — прочитання основною мовою (там умлаути й діакритика).
    chosen = agreeing[-1] if _numbers(readings[2]) == signature and readings[2] else agreeing[0]
    return chosen, count < 2


def read_table(image: np.ndarray, rows: list[int], cols: list[int], languages: str, px_mm: float) -> list[list[str]]:
    # Лише сама лінія геть: більший відступ обрізає хвостик «g», і вона читається як «9».
    pad = max(2, int(px_mm * 0.12))
    out: list[list[str]] = []
    for top, bottom in zip(rows, rows[1:]):
        cells = []
        for left, right in zip(cols, cols[1:]):
            crop = image[top + pad: bottom - pad, left + pad: right - pad]
            if crop.size == 0 or min(crop.shape[:2]) < 6:
                cells.append("")
                continue
            text, doubtful = read_cell(crop, languages)
            text = text.strip(" []|")
            cells.append(text + (" [?]" if doubtful and text else ""))
        if any(cells):
            out.append(cells)
    return out


def find_text_blocks(
    ink: np.ndarray, px_mm: float, exclude: list[tuple[int, int, int, int]]
) -> tuple[list[tuple[int, int, int, int]], np.ndarray]:
    """Текстові блоки і карта міток: кожен блок читається лише своїми пікселями."""
    horizontal, vertical = _line_masks(ink, px_mm)
    text_ink = cv2.bitwise_and(ink, cv2.bitwise_not(cv2.bitwise_or(horizontal, vertical)))
    for x, y, w, h in exclude:
        text_ink[y:y + h, x:x + w] = 0
    # Літери → рядки → абзаци. Ширший проміжок (колонки) лишається розривом.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(px_mm * 1.6)), max(3, int(px_mm * 1.1))))
    joined = cv2.morphologyEx(text_ink, cv2.MORPH_CLOSE, kernel)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    blocks = []
    keep = np.zeros(count, np.int32)
    for index in range(1, count):
        x, y, w, h, area = stats[index]
        if w < px_mm * 2 and h < px_mm * 2:
            continue
        if area < px_mm * px_mm * 2:
            continue
        blocks.append((int(x), int(y), int(w), int(h)))
        keep[index] = len(blocks)
    return blocks, keep[labels]


def extract_text(
    path: str,
    language: str = "auto",
    dpi: float = 400.0,
    progress: Progress | None = None,
    cancel: Callable[[], bool] | None = None,
) -> LabelText:
    """Текст макета блоками. language — двобуквений код або «auto»."""

    def step(fraction: float, message: str) -> None:
        if progress is not None:
            progress(fraction, message)

    step(0.02, "Шукаю текстовий шар PDF")
    layer = text_layer(path)
    letters = len(re.findall(r"[^\W\d_]", layer))
    if letters >= 60:
        lang = language if language != "auto" else detect_language(layer)
        result = LabelText(path, lang, "pdf-text")
        paragraphs = [p for p in re.split(r"\n\s*\n", layer) if p.strip()]
        if len(paragraphs) <= 1:
            paragraphs = [line for line in layer.split("\n") if line.strip()]
        for paragraph in paragraphs:
            text = join_lines(paragraph.split("\n"))
            if text:
                result.blocks.append(TextBlock(text, classify_section(text)))
        result.notes.append("Текст узято з PDF без розпізнавання.")
        step(1.0, "Готово")
        return result

    step(0.06, "Рендер макета без фото")
    render = load_layout(path, dpi)
    image = render.vector if render.vector is not None else render.full
    if not render.is_pdf and image.shape[1] < 2500:
        factor = 2500 / image.shape[1]
        image = cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)
    px_mm = image.shape[1] / max(render.width_mm, 1.0)
    ink = _ink_mask(image, px_mm)

    available = available_ocr_languages()
    tables = find_tables(ink, px_mm)
    table_boxes = [t[0] for t in tables]
    boxes, labels = find_text_blocks(ink, px_mm, table_boxes)
    label_of = {box: index for index, box in enumerate(boxes, start=1)}
    boxes_by_size = sorted(boxes, key=lambda b: -(b[2] * b[3]))
    if language == "auto":
        step(0.12, "Визначаю мову")
        def probe(languages: str) -> str:
            sample = []
            for box in boxes_by_size[:8]:
                lines, _turns, _conf = read_block(
                    _crop(image, box, px_mm, labels, label_of[box]), languages, box[3] > box[2] * 1.6
                )
                sample.extend(lines)
            return " ".join(sample)

        sample = probe("eng")
        latin = {c for c in available if c not in {"ru", "uk", "bg", "ka"}}
        lang = detect_language(sample, latin | {"en"})
        if lang == "en" and not _english_evidence(sample):
            # Англійська модель читає кирилицю як латиницю-двійника («ТОРТ» → «TOPT»), грузинське — як сміття.
            # Якщо англійських слів не видно — перечитуємо пробні блоки разом із кирилицею й грузинською.
            other = [LANGUAGES[c][0] for c in ("uk", "ru", "ka") if c in available]
            if other:
                second = detect_language(probe("+".join(["eng"] + other)), {"uk", "ru", "ka"} | latin | {"en"})
                if second in {"uk", "ru", "ka", "bg"}:
                    lang = second
            if not re.search(r"[A-Za-z]{3,}", sample) and lang == "en":
                lang = "uk"
    else:
        lang = language
    result = LabelText(path, lang, "ocr")
    tess_lang = LANGUAGES.get(lang, ("eng", ""))[0]
    if lang not in available:
        result.notes.append(
            f"Немає моделі розпізнавання «{tess_lang}» ({LANGUAGES.get(lang, ('', lang))[1]}). Читаю англійською;"
            " завантажте мовні моделі: «Моделі перекладу.bat»."
        )
        tess_lang = "eng"

    found: list[TextBlock] = []
    total = len(boxes) + len(tables)
    for index, box in enumerate(sorted(boxes, key=lambda b: (b[1], b[0])), start=1):
        if cancel is not None and cancel():
            break
        step(0.15 + 0.75 * index / max(total, 1), f"Читаю блок {index} із {total}")
        lines, turns, confidence = read_block(
            _crop(image, box, px_mm, labels, label_of[box]), tess_lang, box[3] > box[2] * 1.6
        )
        text = clean_ocr(join_lines(lines))
        if not _worth_keeping(text, confidence):
            continue
        found.append(TextBlock(text, classify_section(text), box, turns, round(confidence, 1)))
    for index, (box, rows, cols) in enumerate(tables, start=1):
        if cancel is not None and cancel():
            break
        step(0.9, f"Читаю таблицю {index}")
        cells = read_table(image, rows, cols, tess_lang, px_mm)
        cells, table_notes = check_nutrition(cells, portion_from_text(" ".join(b.text for b in found)))
        result.notes.extend(table_notes)
        if cells:
            flat = " ".join(" ".join(r) for r in cells)
            found.append(TextBlock(flat, "nutrition" if classify_section(flat) in {"nutrition", "other"} else classify_section(flat),
                                   box, 0, 90.0, cells))
    found.sort(key=lambda block: (block.box[1], block.box[0]))
    found = _dedupe(found)
    _name_first_blocks(found)
    result.blocks = found
    if render.vector is not None:
        result.notes.append("Текст розпізнано з векторного шару PDF (шрифти в кривих), фото прибрано.")
    else:
        result.notes.append("Текст розпізнано з растрового зображення.")
    step(1.0, "Готово")
    return result


def _crop(
    image: np.ndarray, box: tuple[int, int, int, int], px_mm: float, labels: np.ndarray | None = None, label: int = 0
) -> np.ndarray:
    """Ділянка блока. Чужі блоки (орнамент поруч, сусідня колонка) зафарбовуються фоном."""
    x, y, w, h = box
    pad = int(px_mm * 1.0)
    height, width = image.shape[:2]
    y0, y1, x0, x1 = max(0, y - pad), min(height, y + h + pad), max(0, x - pad), min(width, x + w + pad)
    crop = image[y0:y1, x0:x1].copy()
    if labels is not None and label:
        own = (labels[y0:y1, x0:x1] == label).astype(np.uint8)
        own = cv2.dilate(own, np.ones((max(3, int(px_mm * 0.6)),) * 2, np.uint8)) > 0
        background = np.median(crop[~own], axis=0) if (~own).any() else np.median(crop.reshape(-1, 3), axis=0)
        crop[~own] = background.astype(np.uint8)
    return cv2.copyMakeBorder(crop, 10, 10, 10, 10, cv2.BORDER_REPLICATE)


def _worth_keeping(text: str, confidence: float) -> bool:
    words = re.findall(r"[^\W\d_]{3,}", text)
    numbers = re.findall(r"\d", text)
    if confidence < 70:
        return False
    if not words and len(numbers) < 2:
        return False
    letters = len(re.findall(r"[^\W\d_]", text))
    junk = len(re.findall(r"[^\w\s.,;:()\[\]%°*+\-/'\"«»!?&=]", text))
    return junk <= max(2, letters * 0.15)


def _name_first_blocks(blocks: list[TextBlock]) -> None:
    """Великі короткі написи без ключових слів — назва й опис виробу."""
    if not blocks:
        return
    heights = sorted(block.box[3] for block in blocks)
    median = heights[len(heights) // 2]
    for block in blocks:
        if block.section == "other" and len(block.text) <= 80 and block.box[3] >= median:
            block.section = "name"


def _dedupe(blocks: list[TextBlock]) -> list[TextBlock]:
    """Той самий напис на кількох клапанах — один раз. Блок усередині таблиці — геть."""
    seen: set[str] = set()
    tables = [b.box for b in blocks if b.table]
    out = []
    for block in blocks:
        key = re.sub(r"\W+", "", block.text.casefold())
        if not block.table and key in seen:
            continue
        if not block.table and any(_inside(block.box, t) for t in tables):
            continue
        seen.add(key)
        out.append(block)
    return out


def _inside(box, outer) -> bool:
    x, y, w, h = box
    ox, oy, ow, oh = outer
    return x >= ox and y >= oy and x + w <= ox + ow and y + h <= oy + oh


# ------------------------------------------------------- перевірка таблиці

_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _value(token: str) -> float:
    return float(token.replace(",", "."))


def _consistent(per100: float, portion_value: float, portion: float) -> bool:
    expected = per100 * portion / 100.0
    return abs(expected - portion_value) <= max(0.06 * expected, 0.15, 1.0 if expected >= 100 else 0.0)


def _comma_variants(token: str) -> list[str]:
    """«49» → «4,9»: розпізнавання іноді губить кому."""
    if "," in token or "." in token or len(token) < 2:
        return []
    return [token[:i] + "," + token[i:] for i in range(1, len(token))]


def portion_from_text(text: str) -> float | None:
    """Маса порції з тексту етикетки: «(=95g)», «Portion = 80 g», «1 porcja (30 g)»."""
    for pattern in (r"\(\s*=\s*(\d+(?:[.,]\d+)?)\s*g\s*\)", r"(?:portion|porcja|porción|portie|порці\w*)\W{0,6}(\d+(?:[.,]\d+)?)\s*g"):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return _value(match.group(1))
    return None


def check_nutrition(table: list[list[str]], fallback_portion: float | None = None) -> tuple[list[list[str]], list[str]]:
    """Звіряє «на 100 г» і «на порцію» арифметикою. Повертає таблицю з позначками і примітки.

    Порція береться із заголовка («Pro Portion* = 80 g»). Якщо число не сходиться,
    а з комою сходиться («49» → «4,9»), кома ставиться і це записується в примітки.
    Інакше клітинка позначається «[не сходиться]».
    """
    notes: list[str] = []
    if not table or len(table[0]) < 2:
        return table, notes
    header = " ".join(table[0])
    match = re.search(r"(?:portion|porcja|porci[oó]n|portie|порці|порци)[^\d]{0,8}(\d+(?:[.,]\d+)?)\s*g", header, re.IGNORECASE)
    if match:
        portion = _value(match.group(1))
    elif fallback_portion:
        portion = fallback_portion
    else:
        return table, notes
    if not 1 <= portion <= 2000:
        return table, notes
    fixed = [list(row) for row in table]
    for row_index, row in enumerate(fixed[1:], start=1):
        if len(row) < 2:
            continue
        left = _NUM.findall(row[0])
        right = _NUM.findall(row[-1])
        if not left or not right or len(left) != len(right):
            continue
        for a, b in zip(left, right):
            if _consistent(_value(a), _value(b), portion):
                continue
            repaired = False
            for col, token, other, as_per100 in ((0, a, b, True), (len(row) - 1, b, a, False)):
                for variant in _comma_variants(token):
                    ok = _consistent(_value(variant), _value(other), portion) if as_per100 else _consistent(_value(other), _value(variant), portion)
                    if ok:
                        row[col] = re.sub(rf"(?<![\d,.]){re.escape(token)}(?![\d,.])", variant, row[col], count=1)
                        notes.append(f"Таблиця: «{token}» прочитано без коми, за розрахунком це «{variant}». Звірте з макетом.")
                        repaired = True
                        break
                if repaired:
                    break
            if not repaired:
                for col in (0, len(row) - 1):
                    if "[не сходиться]" not in row[col]:
                        row[col] = row[col].replace(" [?]", "") + " [не сходиться]"
                label = re.sub(r"[\d,.]+.*", "", row[0]).strip() or f"рядок {row_index}"
                notes.append(
                    f"Таблиця, «{label}»: {a} на 100 г і {b} на порцію {portion:g} г не сходяться арифметикою —"
                    " одне з чисел прочитано неправильно. Звірте з макетом."
                )
    return fixed, notes
