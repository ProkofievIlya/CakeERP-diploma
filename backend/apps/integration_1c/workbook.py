"""Розбір робочого файлу технолога (xlsx з калькуляціями) — чисті функції без БД.

Файл (див. docs/1C.md, «Файл технолога»): листи за групами виробів, на кожному — блоки-калькуляції:

    Назва виробу / НФ                 ← 1–3 рядки заголовка (текст лише в колонці A)
    Назва складових | | од. | на 1 од.  ← рядок шапки (у колонці C — не одиниця): пропускається
    <тип> <назва>   | | кг  | 0,25 | ціна | сума   ← рядки складу
    ...             | |     | 1,52 |      | сума   ← підсумок (колонка A порожня): кінець блоку

Тип рядка — перше слово колонки A: «П/Ф», «Н/Ф» — напівфабрикат; слово з «мат» (витратні матеріали) —
упаковка; слово сировини — сировина; без відомого префікса — назва цілком (напівфабрикат, якщо такий блок є
у файлі, інакше сировина з позначкою «перевірити»). Норма — на 1 одиницю виробу (1 кг або 1 шт); запис на
кшталт «0,7 / 18000» (норма / заміс) — береться перше число. Ціни з файлу не імпортуються: ціни дає 1С.

Другий формат — калькуляції «на підпис» (один лист = один товар, колонки B–G, розшифровка НФ): його розбирає
apps/integration_1c/signoff.py; формат визначається для кожного листа окремо. Читаються .xlsx (openpyxl) і старий
.xls (xlrd).

Реальні файли підприємства в репозиторій не потрапляють; тести будують синтетичний файл.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any

# «м.п.» (погонні метри стрічки) рахуються як штучна одиниця: в 1С стрічку обліковують у метрах, не за масою
UNITS = {"кг": "kg", "шт": "pcs", "г": "g", "л": "l", "м.п": "pcs", "м": "pcs"}
MAX_TITLE_ROWS = 3
LAB_SHEET = re.compile(r"пророб|прораб", re.I)  # sheet names of trial recipes (Ukrainian and old spelling)
_SEMI_PREFIX = re.compile(r"^[пн]/ф\.?$", re.I)
_PACK_PREFIX = re.compile(r"мат", re.I)
# the raw-material word in the spellings used in the files («Сырьё», «Сырье», «Сировина», «Сыр.»), not «Сироп» or «Сыр»
_RAW_PREFIX = re.compile(r"^(с[иы]рь[её]?|сиро?вина|с[иы]р\.)$", re.I)  # also the typo «Сирвина»
_SPACED_PACK = re.compile(r"^(\S*\.)\s+(мат\.?)", re.I)  # «Расх. мат. Блістер» → «Расх.мат. Блістер»
_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")
_MASS_IN_TITLE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(кг|гр|г)(?![а-яіїє])", re.I)
_PIECE_IN_TITLE = re.compile(r"шт", re.I)


@dataclass
class Line:
    type: str  # RAW | PACK | SEMI | ANY (no known prefix: resolved after the whole file is read)
    name: str
    unit: str  # kg | pcs | g | l
    qty: Decimal
    row: int
    ref: Block | None = None  # the semi-product block this line uses, when the sheet says it (sign-off format)


@dataclass
class Block:
    sheet: str
    row: int
    title: str
    lines: list[Line] = field(default_factory=list)
    # sign-off format (signoff.py): what the sheet says directly instead of guessing from the title
    kind: str = ""  # PRODUCT | SEMI
    pieces: bool = False
    mass_g: Decimal | None = None
    yield_g: Decimal | None = None  # «Вихід» of a semi-product block, grams per the norms of its lines
    ean: str = ""
    label: str = ""  # the retail chain or own brand of the SKU («Мережа А», «ОПТ»)

    @property
    def lab(self) -> bool:
        return bool(LAB_SHEET.search(self.sheet))

    @property
    def per_piece(self) -> bool:
        return self.pieces or bool(_PIECE_IN_TITLE.search(self.title))

    def piece_mass_g(self) -> Decimal | None:
        """Маса виробу із заголовка («0,100 на 1шт», «(0,3 кг)», «250 г»); None, якщо не вказано або це заміс."""
        if self.mass_g is not None:
            return self.mass_g
        m = _MASS_IN_TITLE.search(self.title)
        if m:
            v = to_decimal(m.group(1))
            if v is not None and v > 0:
                grams = v * 1000 if m.group(2).lower() == "кг" or v < 1 else v
                return grams if grams <= 10000 else None  # «на 25000 кг тіста» is a batch, not a product
        if self.per_piece:
            n = _NUMBER.search(self.title.replace(" ", ""))
            v = to_decimal(n.group(0)) if n else None
            if v is not None and 0 < v < 10:  # «Кулич 0,100 на 1шт» = kilograms
                return v * 1000
        return None


@dataclass
class Workbook:
    blocks: list[Block]
    warnings: list[str]


def to_decimal(v: Any) -> Decimal | None:
    """Число з клітинки: 0,25 · «0,7 / 18000» (перше число) · None для порожнього й тексту без чисел."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        d = Decimal(str(v))
    else:
        m = _NUMBER.search(str(v).replace("\xa0", "").replace(" ", ""))
        if not m:
            return None
        try:
            d = Decimal(m.group(0).replace(",", "."))
        except InvalidOperation:
            return None
    return d if d.is_finite() else None


def clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


_LATIN_LOOKALIKES = str.maketrans("CcPpOoAaEeXxHKMTB", "СсРрОоАаЕеХхНКМТВ")


def split_type(text: str) -> tuple[str, str]:
    """(тип, назва) з колонки A: «Сировина Борошно» → (RAW, «Борошно»), «П/Ф Крем» → (SEMI, «Крем»)."""
    text = _SPACED_PACK.sub(r"\1\2", text)
    first, _, rest = text.partition(" ")
    first = first.translate(_LATIN_LOOKALIKES)  # the prefix is sometimes typed with a Latin C
    rest = rest.strip()
    # «Витр.мат.Упаковка» — prefix glued to the name
    glued = re.match(r"^(\S*мат\.?(?:ер\.?)?)([^\W\d_].*)$", first, re.I)
    if glued and not rest:
        return "PACK", glued.group(2)
    if glued and _PACK_PREFIX.search(glued.group(1)):
        return "PACK", f"{glued.group(2)} {rest}".strip()
    if _SEMI_PREFIX.match(first):
        return "SEMI", rest
    if _PACK_PREFIX.search(first) and len(first) <= 12:
        return "PACK", rest
    if _RAW_PREFIX.match(first) and len(first) <= 8:
        return "RAW", rest
    return "ANY", text


def parse_sheet(name: str, rows: Iterable[tuple[int, list[Any]]], warnings: list[str]) -> list[Block]:
    """Блоки одного листа. Рядки — (номер, [A..F]). Попередження — головною мовою (йдуть у журнал обміну)."""
    blocks: list[Block] = []
    titles: list[str] = []  # text-only rows since the previous block: the last ones are the block title
    current: Block | None = None
    for i, (a, b, c, d, _e, _f) in rows:
        a_txt, c_txt = clean(a), clean(c).lower().rstrip(".")
        if a_txt.isdigit() and clean(b):  # numbered list: the name is in column B
            a_txt = clean(b)
        unit = UNITS.get(c_txt)
        typ, item = split_type(a_txt) if a_txt else ("ANY", "")
        if a_txt and unit:
            if current is None:
                title = " — ".join(titles[-MAX_TITLE_ROWS:]) or f"{name}, {i}"
                current, titles = Block(sheet=name, row=i, title=title), []
                blocks.append(current)
            qty = to_decimal(d)
            if not item or qty == 0:
                continue  # template placeholder («Расх.мат.» without a name) or an unused line
            if qty is None and d is None:
                continue  # empty template row
            if qty is None or qty < 0:
                warnings.append(f"{name}!{i}: «{a_txt}» — немає норми")
                continue
            current.lines.append(Line(type=typ, name=item, unit=unit, qty=qty, row=i))
        elif current is not None:
            if not a_txt and c is None and d is None:
                continue  # empty row inside a block
            if a_txt and not c_txt and typ != "ANY":
                warnings.append(f"{name}!{i}: «{a_txt}» — немає одиниці виміру")
                continue
            current = None  # totals row, a new title or a header: the block is over
            titles = [a_txt[:120]] if a_txt and not c_txt else []
        elif a_txt and not c_txt:
            titles.append(a_txt[:120])
    return [b for b in blocks if b.lines]


OLE_MAGIC = b"\xd0\xcf\x11\xe0"  # the old binary .xls (Excel 97–2003)
MAX_COLS = 8


def read_sheets(raw: bytes) -> list[tuple[str, list[tuple[int, list[Any]]]]]:
    """Усі листи файлу як (назва, [(номер рядка, [A..H])]). xlsx — openpyxl через defusedxml (захист від XXE
    та «XML-бомб»), xls — xlrd (лише значення, без макросів)."""
    pad = [None] * MAX_COLS
    sheets: list[tuple[str, list[tuple[int, list[Any]]]]] = []
    if raw[:4] == OLE_MAGIC:
        import xlrd

        book = xlrd.open_workbook(file_contents=raw, on_demand=True)
        try:
            for sh in book.sheets():
                rows = []
                for r in range(sh.nrows):
                    vals = [v if v != "" else None for v in sh.row_values(r, 0, min(sh.ncols, MAX_COLS))]
                    rows.append((r + 1, [*vals, *pad][:MAX_COLS]))
                sheets.append((sh.name, rows))
        finally:
            book.release_resources()
        return sheets
    import openpyxl

    wb = openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            cells = ws.iter_rows(max_col=MAX_COLS, values_only=True)
            sheets.append((ws.title, [(i, [*row, *pad][:MAX_COLS]) for i, row in enumerate(cells, 1)]))
    finally:
        wb.close()
    return sheets


def parse(raw: bytes) -> Workbook:
    """Розбирає xlsx або xls: кожен лист — у своєму форматі (робочий файл або калькуляція «на підпис»)."""
    from apps.integration_1c import signoff

    warnings: list[str] = []
    blocks: list[Block] = []
    signed: list[tuple[str, list[tuple[int, list[Any]]]]] = []
    for name, rows in read_sheets(raw):
        if signoff.is_signoff(rows):
            signed.append((name, rows))
        else:
            blocks.extend(parse_sheet(name, ((i, r[:6]) for i, r in rows), warnings))
    if signed:
        blocks.extend(signoff.parse_sheets(signed, warnings))
    return Workbook(blocks=blocks, warnings=warnings)


# ---- dry matter, fat and sugar of raw materials (sheets «Расчет Сахар, жир», «Расчет влага», «тех карта жир») ------

_DRY_HEAD = re.compile(r"сух", re.I)
_FAT_HEAD = re.compile(r"жир", re.I)
_SUGAR_HEAD = re.compile(r"сахар|цукор", re.I)
_NAME_HEAD = re.compile(r"наимен|найменув|назва", re.I)
_STOP = re.compile(r"^(итого|разом|всього|выход|вихід)", re.I)
_SKIP_NAME = re.compile(r"^(№|%|факт|в натуре|в сухих)", re.I)
MAX_SOLIDS_ROWS = 80


@dataclass
class Solids:
    """Показники сировини з розрахункових листів файлу технолога: СР, жир і цукор у % (= г на 100 г)."""

    name: str
    sheet: str
    row: int
    dry: Decimal | None
    fat: Decimal | None
    sugar: Decimal | None


def _pct(v: Any) -> Decimal | None:
    """Відсоток 0…100 з клітинки; текст — лише якщо це саме число («85,5»), не «#DIV/0!» і не «0,7 / 18000»."""
    if isinstance(v, str) and not _NUMBER.fullmatch(v.strip()):
        return None
    d = to_decimal(v)
    return d if d is not None and 0 <= d <= 100 else None


def _header(row: list[Any]) -> tuple[int, int | None, int | None, int] | None:
    """(колонка СР, жиру, цукру, назви) для рядка шапки розрахунку; None — це не шапка."""
    texts = [clean(v) if isinstance(v, str) else "" for v in row]
    dry = next((i for i, t in enumerate(texts) if _DRY_HEAD.search(t) and len(t) < 40), None)
    if dry is None:
        return None
    name = next((i for i, t in enumerate(texts) if _NAME_HEAD.search(t) and i < dry), None)
    after = name if name is not None else -1
    fat = next((i for i, t in enumerate(texts) if i > after and i != dry and _FAT_HEAD.search(t) and len(t) < 20), None)
    sugar = next((i for i, t in enumerate(texts) if i > after and _SUGAR_HEAD.search(t) and len(t) < 20), None)
    if name is None and fat is None and sugar is None:
        return None  # a sub-header such as «в сухих веществах | % | факт»
    return dry, fat, sugar, (name if name is not None else 0)


def parse_solids_sheet(sheet: str, rows: list[tuple[int, list[Any]]]) -> list[Solids]:
    """Рядки сировини під кожною шапкою з колонкою сухих речовин, до «Итого»/«Выход» або порожнечі."""
    out: list[Solids] = []
    i = 0
    while i < len(rows):
        head = _header(rows[i][1])
        i += 1
        if head is None:
            continue
        dry_col, fat_col, sugar_col, name_col = head
        blanks = 0
        for n, row in rows[i : i + MAX_SOLIDS_ROWS]:
            if _header(row) is not None:
                break
            texts = [clean(v) for v in row]
            name = next((texts[c] for c in range(name_col, dry_col) if texts[c] and not texts[c].isdigit()), "")
            if not name and all(not t for t in texts):
                blanks += 1
                if blanks >= 2:
                    break
                continue
            blanks = 0
            if _STOP.match(name):
                break
            if not name or _SKIP_NAME.match(name) or "=" in name:
                continue
            typ, item = split_type(name)
            if typ in ("SEMI", "PACK") or len(item) < 3:
                continue
            dry = _pct(row[dry_col])
            if dry is None:
                continue
            fat = _pct(row[fat_col]) if fat_col is not None else None
            sugar = _pct(row[sugar_col]) if sugar_col is not None else None
            out.append(Solids(item[:255], sheet, n, dry, fat, sugar))
        i += 1
    return out


def parse_solids(raw: bytes) -> list[Solids]:
    """СР, жир і цукор сировини з усіх листів файлу технолога (openpyxl читає XML через defusedxml)."""
    import openpyxl

    wb = openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=True)
    out: list[Solids] = []
    try:
        for ws in wb.worksheets:
            rows = [
                (i, [*row, *([None] * 16)][:16]) for i, row in enumerate(ws.iter_rows(max_col=16, values_only=True), 1)
            ]
            out.extend(parse_solids_sheet(ws.title, rows))
    finally:
        wb.close()
    return out
