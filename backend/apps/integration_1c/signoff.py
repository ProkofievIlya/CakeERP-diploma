"""Калькуляції «на підпис» (xls/xlsx технолога) → блоки для імпорту рецептур — чисті функції без БД.

Формат (один лист = один товар, SKU для мережі чи власної марки):

    ТОВ …; Розроблено: <технолог> | Затверджено: <дата>; «Технологічна карта № …»
    B: «Найменування продукції  <назва з масою>»          ← назва виробу
    B: «Одиниця виміру» | C: «Шт»                          ← норми на 1 шт
    B: «Штрих код» | C: <EAN> | E або H: <мережа>          ← штрихкод і мережа (Мережа А, ОПТ, Мережа Б…)
    B: «Готова продукція»; «Найменування складових | од. | на 1 одиницю | ціна | собівартість»
    B: <тип> <назва> | D: од. | E: норма на 1 шт | F: ціна | G: = E × F   ← склад виробу; після порожнього
                                                                             рядка — упаковка й етикетка
    B: «Вартість разом» | G: = SUM
    B: «Найменування напівфабрикату:» | C: <назва НФ>      ← розшифровка кожного НФ (склад на 1 кг виходу)
    B: <тип> <назва> | D: од. | E: норма
    B: «Ітого:» | E: = SUM (закладка);  B: «Вихід:» | E: 1,0 (кг)
    B: «Узгоджено» — підписи

Рядок виробу з НФ прив'язується до розшифровки на тому самому листі за схожістю назв («Тісто заварне» ↔
«П/ф Тісто для заварного»). Один і той самий НФ повторюється на багатьох листах: однаковий склад стає одним
блоком, інший склад під тією самою назвою — окремим «(варіант N)» із попередженням. Ціни з файлу не імпортуються
(їх дає 1С), але перевіряються: немає ціни, сума ≠ норма × ціна, різна ціна НФ у різних картках, той самий
штрихкод на кількох листах — усе йде попередженнями в журнал обміну.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from apps.integration_1c.matching import canonical, similarity
from apps.integration_1c.workbook import UNITS, Block, Line, clean, split_type, to_decimal

Rows = list[tuple[int, list[Any]]]

PRODUCT_HEAD = "найменування продукції"
SEMI_HEAD = "найменування напівфабрикату"
REF_SCORE = 0.6  # a product line and a semi-product block on the same sheet are the same thing from this similarity
SUM_TOLERANCE = Decimal("0.01")
_EAN = re.compile(r"(?<!\d)(\d{8}|\d{12,14})(?!\d)")
_PACK_WORDS = re.compile(
    r"контейнер|плівк|етикет|этикет|коробк|упаковк|гофро|папір|газ запайк|блістер|бокс|серветк|лент|стрічк|"
    r"кліпс|обічайк|лоток|пакет|підложк|кришк",
    re.I,
)
_MASS_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(кг|гр|г)(?![а-яіїєa-z])", re.I)
_BARE_NUMBER = re.compile(r"(?<![№\d.,])(\d+(?:[.,]\d+)?)")
_QUOTES = "\"'«»“”„ "


def _lower(v: Any) -> str:
    return clean(v).lower()


def _text(v: Any) -> str:
    """Текст клітинки; число-штрихкод з xls приходить як 4823096521688.0 — без «.0»."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return clean(v)


def is_signoff(rows: Rows) -> bool:
    """Лист у форматі калькуляції «на підпис»: у колонці B є «Найменування продукції» або «…напівфабрикату»."""
    return any(_lower(r[1]).startswith((PRODUCT_HEAD, SEMI_HEAD)) for _, r in rows)


def _num(d: Decimal) -> str:
    """Число для попередження: 14,5 замість 14.50 чи 1.45E+1."""
    return format(d.normalize(), "f").replace(".", ",")


def mass_from_title(title: str) -> Decimal | None:
    """Маса 1 шт у грамах з назви: «125г», «0,350г», «1,0кг», а без одиниці — останнє число («… ДЕМО 650» = 650 г,
    «… 1,2» = 1,2 кг)."""
    m = _MASS_UNIT.search(title)
    v = to_decimal(m.group(1)) if m else None
    if m and v:
        grams = v * 1000 if m.group(2).lower() == "кг" or v < 1 else v
        return grams if grams <= 10000 else None
    numbers = [to_decimal(x) for x in _BARE_NUMBER.findall(title)]
    last = next((n for n in reversed(numbers) if n), None)
    if last is None:
        return None
    grams = last * 1000 if last < 10 else last
    return grams if 10 <= grams <= 10000 else None


class _Sheet:
    """Розбір одного листа: виріб, розшифровки НФ і зауваження до цін."""

    def __init__(self, name: str, rows: Rows, warnings: list[str]) -> None:
        self.name, self.rows, self.warnings = name, rows, warnings
        self.product: Block | None = None
        self.semis: list[Block] = []
        self.semi_prices: list[tuple[str, Decimal]] = []  # (name of a semi-product line, price in the file)
        self.label = ""
        self.unlinked: list[Line] = []  # lines that may be semi-products without a breakdown on this sheet

    def warn(self, row: int, msg: str) -> None:
        self.warnings.append(f"{self.name}!{row}: {msg}")

    def parse(self) -> None:
        pieces, ean = False, ""
        current: Block | None = None
        collect = after_gap = False
        for i, r in self.rows:
            b = _lower(r[1])
            if b.startswith("узгоджено"):
                break
            if b.startswith(PRODUCT_HEAD):
                title = clean(r[1])[len(PRODUCT_HEAD) :].strip(" :") or clean(r[2])
                self.product = Block(sheet=self.name, row=i, title=title, kind="PRODUCT")
                self.label = self.label or _label(r[7])
                current, collect = None, False
            elif b.startswith("штрих код"):
                text = " ".join(_text(x) for x in (r[1], r[2], r[3], r[4], r[7]) if x is not None)
                found = _EAN.search(text)
                ean = found.group(1) if found else ""
                rest = _EAN.sub(" ", clean(text)[len("штрих код") :])
                self.label = self.label or _label(rest)
            elif b.startswith("одиниця виміру"):
                if current is None and self.product is not None:
                    pieces = _lower(r[2]).startswith("шт")
                elif current is not None and not current.title:
                    current.title = _semi_title(clean(r[3]) if _lower(r[3]).rstrip(".") not in UNITS else "")
            elif b.startswith("готова продукція"):
                current, collect, after_gap = None, False, False
            elif b.startswith(SEMI_HEAD):
                current = Block(sheet=self.name, row=i, title=_semi_title(clean(r[2])), kind="SEMI")
                self.semis.append(current)
                collect = False
            elif b.startswith("найменування складових"):
                collect = True
            elif b.startswith(("вартість", "ітого", "итого")):
                collect = False
            elif b.startswith(("вихід", "выход")):
                out = to_decimal(r[4])
                if current is not None and out is not None and out > 0:
                    current.yield_g = (out * 1000).quantize(Decimal("0.001"))
            elif collect:
                block = current if current is not None else self.product
                if block is None:
                    continue
                if not b and all(x is None for x in r[2:7]):
                    after_gap = after_gap or (block is self.product and bool(block.lines))
                    continue
                self._line(block, i, r, after_gap)
        if self.product is not None:
            p = self.product
            p.pieces, p.ean, p.label = pieces, ean, self.label
            p.mass_g = mass_from_title(p.title) if pieces else None
            if self.label and self.label.lower() not in p.title.lower():
                p.title = f"{p.title} ({self.label})"
        for s in self.semis:
            if not s.title:
                s.title = f"{self.name}, {s.row}"
        self._link()

    def _line(self, block: Block, i: int, r: list[Any], after_gap: bool) -> None:
        name = clean(r[1])
        if not name:
            return
        qty = to_decimal(r[4])
        if qty is None or qty == 0:
            return  # «Газ запайка» with 0, an empty template row
        unit = UNITS.get(_lower(r[3]).rstrip("."))
        if qty < 0:
            self.warn(i, f"«{name}» — від'ємна норма")
            return
        if unit is None:
            self.warn(i, f"«{name}» — немає одиниці виміру")
            return
        typ, item = split_type(name)
        if not item:
            return
        if typ == "ANY" and block is self.product and (after_gap or _PACK_WORDS.search(item)):
            typ = "PACK"
        block.lines.append(Line(type=typ, name=item, unit=unit, qty=qty, row=i))
        if block is self.product:
            self._audit(i, typ, item, qty, r)

    def _audit(self, i: int, typ: str, name: str, qty: Decimal, r: list[Any]) -> None:
        price = to_decimal(r[5]) if r[5] is not None else None
        total = to_decimal(r[6]) if r[6] is not None else None
        if price is None:
            self.warn(i, f"«{name}» — у файлі немає ціни, собівартість у файлі занижена")
            return
        if total is not None and abs(total - qty * price) > SUM_TOLERANCE:
            self.warn(i, f"«{name}» — сума {_num(total)} ≠ норма {_num(qty)} × ціна {_num(price)}")
        if typ in ("SEMI", "ANY"):
            self.semi_prices.append((name, price))

    def _link(self) -> None:
        """Рядки з НФ (виробу й НФ) → розшифровки на цьому листі: найсхожіші пари першими, кожна — один раз."""
        blocks = [b for b in (self.product, *self.semis) if b is not None]
        for block in blocks:
            lines = [ln for ln in block.lines if ln.type in ("SEMI", "ANY")]
            targets = [s for s in self.semis if s is not block]
            pairs = sorted(
                ((_score(ln.name, s.title), n, k) for n, ln in enumerate(lines) for k, s in enumerate(targets)),
                reverse=True,
            )
            used_lines: set[int] = set()
            used_targets: set[int] = set()
            for score, n, k in pairs:
                if score < REF_SCORE or n in used_lines or k in used_targets:
                    continue
                lines[n].ref, lines[n].type = targets[k], "SEMI"
                used_lines.add(n)
                used_targets.add(k)
            self.unlinked += [ln for n, ln in enumerate(lines) if n not in used_lines]


_NUMBERED = re.compile(r"№\s*(\d+)")
SAME_NUMBER_SCORE = 0.9


def _score(a: str, b: str) -> float:
    """Схожість назв; той самий номер рецептури («Сіроп для промочки №44» ↔ «Сироп №44») — майже збіг."""
    na, nb = _NUMBERED.findall(a), _NUMBERED.findall(b)
    if na and na == nb:
        return max(similarity(a, b), SAME_NUMBER_SCORE)
    return similarity(a, b)


def _label(v: Any) -> str:
    text = clean(_text(v)).strip(_QUOTES)
    return text[:64] if text and not text.isdigit() else ""


def _semi_title(text: str) -> str:
    typ, name = split_type(text.strip(":").strip())
    return (name if typ != "ANY" else text).strip()[:250]


def _signature(b: Block) -> tuple[Any, ...]:
    lines = sorted((canonical(ln.name), ln.unit, ln.qty.normalize()) for ln in b.lines)
    return (b.yield_g, tuple(lines))


def parse_sheets(sheets: list[tuple[str, Rows]], warnings: list[str]) -> list[Block]:
    """Усі листи «на підпис» файлу → блоки: вироби й НФ без повторів (однаковий склад — один блок)."""
    parsed = []
    for name, rows in sheets:
        sh = _Sheet(name, rows, warnings)
        sh.parse()
        parsed.append(sh)

    # the same semi-product on many sheets: one block per distinct composition
    groups: dict[str, list[tuple[tuple[Any, ...], Block]]] = defaultdict(list)
    same: dict[int, Block] = {}
    semis: list[Block] = []
    for sh in parsed:
        for s in sh.semis:
            if not s.lines:
                continue
            key, sig = canonical(s.title), _signature(s)
            known = next((b for g, b in groups[key] if g == sig), None)
            if known is not None:
                same[id(s)] = known
                continue
            if groups[key]:
                first = groups[key][0][1]
                base = s.title
                s.title = f"{base} (варіант {len(groups[key]) + 1})"
                warnings.append(
                    f"{s.sheet}!{s.row}: НФ «{base}» має інший склад, ніж на аркуші «{first.sheet}» — "
                    f"імпортовано як «{s.title}», перевірте"
                )
            groups[key].append((sig, s))
            semis.append(s)
    products = [sh.product for sh in parsed if sh.product is not None and sh.product.lines]
    kept = {id(s) for s in semis}
    for b in (*products, *semis):
        for ln in b.lines:
            if ln.ref is not None:
                ln.ref = same.get(id(ln.ref), ln.ref)
                if id(ln.ref) not in kept:  # an empty breakdown: found later by name or made a stub
                    ln.ref = None

    # a semi-product the sheet does not break down: the same one from another card of the file
    for sh in parsed:
        for ln in sh.unlinked:
            best = max(((_score(ln.name, s.title), s) for s in semis), key=lambda x: x[0], default=(0.0, None))
            if best[1] is not None and best[0] >= SAME_NUMBER_SCORE:
                ln.ref, ln.type = best[1], "SEMI"
            elif ln.type == "SEMI":
                sh.warn(
                    ln.row,
                    f"НФ «{ln.name}» не розписано в жодній картці файлу — склад дасть 1С, "
                    "інакше рецептура буде без складу",
                )

    # product titles repeat for SKUs of one chain on different sheets: keep them apart
    seen: dict[str, int] = defaultdict(int)
    for p in products:
        seen[p.title] += 1
        if seen[p.title] > 1:
            p.title = f"{p.title} — {p.sheet}"

    eans: dict[str, list[str]] = defaultdict(list)
    for p in products:
        if p.ean:
            eans[p.ean].append(p.sheet)
    for ean, where in eans.items():
        if len(where) > 1:
            warnings.append(f"Штрихкод {ean} стоїть на кількох аркушах: " + ", ".join(f"«{w}»" for w in where))

    prices: dict[str, dict[Decimal, list[str]]] = defaultdict(lambda: defaultdict(list))
    names: dict[str, str] = {}
    for sh in parsed:
        for name, price in sh.semi_prices:
            key = canonical(name)
            names.setdefault(key, name)
            prices[key][price.normalize()].append(sh.name)
    for key, by_price in prices.items():
        if len(by_price) > 1:
            listed = "; ".join(f"{_num(p)} («{where[0]}»)" for p, where in sorted(by_price.items()))
            warnings.append(
                f"Ціна НФ «{names[key]}» різна в картках: {listed}. У програмі ціна НФ рахується з його рецептури."
            )
    return [*products, *semis]
