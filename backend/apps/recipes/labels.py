"""Етикетка виробу (пункти ТЗ 6–7): текст складу за спаданням і перевірка файлу зі штрихкодами.

Склад — сировина всього дерева рецептури (НФ розкладено) за масою нетто в момент закладки, від більшої до
меншої (calc.label_composition). Назва на етикетці — «назва для етикетки» сировини, далі в дужках її
склад-компоненти. Алергени виділено ВЕЛИКИМИ літерами (у звичайному тексті жирний шрифт недоступний).
Текст етикетки — державною мовою, незалежно від мови інтерфейсу.

Перевірка за даними 1С (check_onec): штрихкод, вага й термін придатності з довідника ТМЦ — без файлу.

Перевірка файлу: xlsx або csv з рядками «штрихкод, назва, маса, склад»; колонки визначаються за вмістом,
а не за заголовками (заголовки бувають будь-якою мовою): штрихкод — 8–14 цифр, маса — число, назва — коротший
текст, склад — найдовший текст.
"""

from __future__ import annotations

import csv
import io
import itertools
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.utils.translation import gettext as _

from apps.catalog.domain import ALLERGENS
from apps.catalog.label_names import suggest_label_name
from apps.catalog.models import Ingredient
from apps.core.exceptions import DomainError
from apps.integration_1c.matching import normalize, similarity

from .calc import HUNDRED, THOUSAND, RecipeCalc, ean_valid, label_composition, q
from .models import MonthlyOutput, Recipe
from .selectors import calc_for

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5000
MASS_TOLERANCE_PCT = Decimal(1)
NAME_MIN_SIMILARITY = 0.8
_EAN = re.compile(r"^\d{8,14}$")
_NUM = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(кг|г|kg|g)?\s*$", re.I)


@dataclass
class Part:
    ingredient: int
    name: str
    share_pct: Decimal
    components: str
    allergens: list[str]
    name_suggested: bool = False  # the technologist has not set the label name: it is cleaned from the 1C name

    def text(self) -> str:
        name = self.name.upper() if self.allergens else self.name
        return f"{name} ({self.components})" if self.components else name


def _num(x: Decimal | None, places: int) -> str:
    return (q(x, places) or "—").replace(".", ",")


def label_name(ing: Ingredient) -> str:
    """Назва на етикетці: задана технологом, інакше назва з 1С без тари, фасування й торгової марки."""
    return ing.label_name.strip() or suggest_label_name(ing.name)


def build(recipe: Recipe) -> dict[str, Any]:
    """Дані етикетки за чинною версією: склад за спаданням, алергени, харчова цінність на 100 г, маса, штрихкод."""
    c, r = calc_for(recipe)
    comp = label_composition(recipe.id, r)
    ings = Ingredient.all_objects.in_bulk([i for i, _g in comp])
    total = sum((g for _i, g in comp), Decimal(0))
    parts = [
        Part(
            ingredient=i,
            name=label_name(ings[i]),
            share_pct=g * HUNDRED / total if total > 0 else Decimal(0),
            components=ings[i].composition.strip(),
            allergens=list(ings[i].allergens or []),
            name_suggested=not ings[i].label_name.strip(),
        )
        for i, g in comp
        if i in ings
    ]
    issues = []
    if not parts:
        issues.append(_("У рецептурі немає сировини: склад не складено."))
    if not c.nutrition_complete:
        issues.append(_("Харчова цінність неповна: не в усієї сировини заповнено ккал, білки, жири й вуглеводи."))
    if not c.declaration_complete:
        missing = [label_name(ings[p.ingredient]) for p in parts
                   if ings[p.ingredient].sat_fat is None or ings[p.ingredient].salt is None]  # fmt: skip
        issues.append(
            _("Декларація поживної цінності неповна: не заповнено насичені жири або сіль у сировині: {names}.").format(
                names=", ".join(missing[:10]) or "—"
            )
        )
    suggested = [p.name for p in parts if p.name_suggested]
    if suggested:
        issues.append(
            _(
                "Назву для етикетки не задано: {names}. Взято назву з 1С без тари й фасування — перевірте й задайте "
                "її в картці сировини або через Excel «Харчова цінність»."
            ).format(names=", ".join(suggested[:10]) + (f" і ще {len(suggested) - 10}" if len(suggested) > 10 else ""))
        )
    unverified = [label_name(ings[p.ingredient]) for p in parts if not ings[p.ingredient].allergens_verified]
    if unverified:
        issues.append(_("Алергени не підтверджено технологом: {names}.").format(names=", ".join(unverified[:10])))
    ean = recipe.ean
    if ean and not ean_valid(ean):
        issues.append(_("Неправильна контрольна цифра штрихкоду {ean}.").format(ean=ean))
    mass_g = recipe.piece_mass_g
    return {
        "recipe": recipe.id,
        "name": recipe.name,
        "ean": ean,
        "ean_valid": ean_valid(ean) if ean else None,
        "mass_g": q(mass_g, 0) if mass_g else None,
        "composition": [
            {
                "ingredient": p.ingredient,
                "name": p.name,
                "share_pct": q(p.share_pct, 1),
                "components": p.components,
                "allergen": bool(p.allergens),
                "name_suggested": p.name_suggested,
            }
            for p in parts
        ],
        "allergens": [str(ALLERGENS.get(a, a)) for a in c.allergens],
        "may_contain": [str(ALLERGENS.get(a, a)) for a in c.may_contain],
        "nutrition100": {
            **{k: q(v, 0 if k in ("kcal", "kj") else 1) for k, v in c.nutrition100.items()},
            **{k: (q(v, 1) if c.declaration_complete else None) for k, v in c.declaration100.items()},
        },
        "nutrition_complete": c.nutrition_complete,
        "declaration_complete": c.declaration_complete,
        "text": label_text(recipe, c, parts),
        "issues": issues,
    }


def nutrition_declaration(c: RecipeCalc) -> str:
    """Декларація поживної цінності на 100 г у порядку закону 2639-VIII: енергетична цінність, жири (у т. ч.
    насичені жирні кислоти), вуглеводи (у т. ч. цукри), білки, сіль. Невідомі насичені жири, цукри й сіль
    не друкуються (на це вказує зауваження етикетки)."""
    n, d = c.nutrition100, c.declaration100
    known = c.declaration_complete
    fat = f"жири — {_num(n['fat'], 1)} г"
    carbs = f"вуглеводи — {_num(n['carbs'], 1)} г"
    if known:
        fat += f", у тому числі насичені жирні кислоти — {_num(d['sat_fat'], 1)} г"
        carbs += f", у тому числі цукри — {_num(d['sugars'], 1)} г"
    parts = [f"енергетична цінність — {_num(n['kj'], 0)} кДж / {_num(n['kcal'], 0)} ккал", fat, carbs,
             f"білки — {_num(n['protein'], 1)} г"]  # fmt: skip
    if known:
        parts.append(f"сіль — {_num(d['salt'], 2)} г")
    return "Поживна цінність у 100 г продукту: " + "; ".join(parts) + "."


def label_text(recipe: Recipe, c: RecipeCalc, parts: list[Part]) -> str:
    """Текст для етикетки (державною мовою): склад, алергени, харчова й енергетична цінність, зберігання."""
    lines = [recipe.name]
    if parts:
        lines.append("Склад: " + ", ".join(p.text() for p in parts) + ".")
    if c.may_contain:
        may = ", ".join(str(ALLERGENS.get(a, a)).lower() for a in c.may_contain)
        lines.append(f"Може містити: {may}.")
    if c.nutrition_complete:
        lines.append(nutrition_declaration(c))
    else:  # zeros or a partial sum would understate the values on a printed label
        lines.append("Поживна цінність у 100 г продукту: [не розраховано — заповніть харчову цінність сировини].")
    if recipe.piece_mass_g:
        lines.append(f"Маса нетто: {_num(recipe.piece_mass_g, 0)} г.")
    if recipe.storage or recipe.shelf_life_hours:
        keep = f"Умови зберігання: {recipe.storage}." if recipe.storage else ""
        if recipe.shelf_life_hours:
            keep += f" Термін придатності: {recipe.shelf_life_hours} год."
        lines.append(keep.strip())
    return "\n".join(lines)


# ---- check of the barcode file ---------------------------------------------------------------------------------


@dataclass
class Row:
    row: int
    ean: str = ""
    name: str = ""
    mass_g: Decimal | None = None
    composition: str = ""


@dataclass
class Finding:
    row: int
    ean: str
    name: str
    recipe: int | None = None
    recipe_name: str = ""
    status: str = "ok"  # ok | warn | error
    findings: list[str] = field(default_factory=list)

    def add(self, level: str, text: str) -> None:
        self.findings.append(text)
        if level == "error" or self.status == "ok":
            self.status = level


def _cells(raw: bytes, filename: str) -> list[list[str]]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception as e:
            raise DomainError(_("Не вдалося прочитати xlsx: {e}").format(e=e)) from e
        try:
            ws = wb.worksheets[0]
            return [
                ["" if v is None else str(v).strip() for v in row]
                for row in ws.iter_rows(values_only=True, max_row=MAX_ROWS + 1)
            ]
        finally:
            wb.close()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1251")
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t") if text.strip() else csv.excel
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), dialect)][: MAX_ROWS + 1]


def _mass(v: str) -> Decimal | None:
    m = _NUM.match(v.replace("\xa0", ""))
    if not m:
        return None
    x = Decimal(m.group(1).replace(",", "."))
    unit = (m.group(2) or "").lower()
    if unit in ("кг", "kg") or (not unit and x < 10):
        return x * THOUSAND
    return x


def detect_columns(cells: list[list[str]]) -> dict[str, int]:
    """Номери колонок штрихкоду, назви, маси й складу за вмістом рядків."""
    width = max((len(r) for r in cells), default=0)
    score: dict[str, dict[int, float]] = {"ean": {}, "mass": {}, "text": {}}
    for col in range(width):
        values = [r[col] for r in cells if col < len(r) and r[col]]
        if not values:
            continue
        n = len(values)
        score["ean"][col] = sum(bool(_EAN.match(v.replace(" ", ""))) for v in values) / n
        score["mass"][col] = sum(_mass(v) is not None and not _EAN.match(v) for v in values) / n
        texts = [v for v in values if not _NUM.match(v) and not _EAN.match(v)]
        score["text"][col] = sum(len(v) for v in texts) / n if len(texts) >= n / 2 else 0
    ean = max(score["ean"], key=lambda c: score["ean"][c], default=-1)
    if ean < 0 or score["ean"][ean] < 0.5:
        raise DomainError(_("У файлі не знайдено колонки зі штрихкодами (8–14 цифр)."))
    mass_cols = {c: v for c, v in score["mass"].items() if c != ean and v >= 0.5}
    text_cols = sorted((c for c, v in score["text"].items() if v > 0 and c != ean), key=lambda c: score["text"][c])
    cols = {"ean": ean, "mass": max(mass_cols, key=lambda c: mass_cols[c]) if mass_cols else -1}
    cols["name"] = text_cols[0] if text_cols else -1
    cols["composition"] = text_cols[-1] if len(text_cols) > 1 else -1
    return cols


def read_rows(raw: bytes, filename: str) -> list[Row]:
    if len(raw) > MAX_BYTES:
        raise DomainError(_("Файл більший за {n} МБ.").format(n=MAX_BYTES // 1024 // 1024))
    cells = _cells(raw, filename)
    if len(cells) > MAX_ROWS:
        raise DomainError(_("У файлі більше {n} рядків.").format(n=MAX_ROWS))
    cols = detect_columns(cells)

    def get(r: list[str], key: str) -> str:
        c = cols[key]
        return r[c] if 0 <= c < len(r) else ""

    rows = []
    for i, r in enumerate(cells, 1):
        ean = get(r, "ean").replace(" ", "")
        if not _EAN.match(ean):
            continue  # header or an empty row
        rows.append(Row(i, ean, get(r, "name"), _mass(get(r, "mass")), get(r, "composition")))
    return rows


def _key_word(name: str) -> str:
    words = [w for w in normalize(name).split() if len(w) >= 3]
    return words[0][:5] if words else ""


def check(raw: bytes, filename: str) -> list[Finding]:
    """Звіряє кожен рядок файлу з рецептурою: штрихкод, назва, маса, склад і його порядок, алергени."""
    rows = read_rows(raw, filename)
    by_ean = {r.ean: r for r in Recipe.objects.filter(scope="PRODUCTION").exclude(ean="")}
    products = list(Recipe.objects.filter(scope="PRODUCTION", kind="PRODUCT"))
    out = []
    for row in rows:
        f = Finding(row.row, row.ean, row.name)
        if not ean_valid(row.ean):
            f.add("error", _("неправильна контрольна цифра штрихкоду"))
        rec = by_ean.get(row.ean)
        if rec is None and row.name:
            best = max(products, key=lambda p: similarity(p.name, row.name), default=None)
            if best is not None and similarity(best.name, row.name) >= NAME_MIN_SIMILARITY:
                rec = best
                f.add("warn", _("штрихкоду немає в програмі; рецептуру знайдено за назвою"))
        if rec is None:
            f.add("error", _("виріб не знайдено в програмі"))
            out.append(f)
            continue
        f.recipe, f.recipe_name = rec.id, rec.name
        if row.name and similarity(rec.name, row.name) < NAME_MIN_SIMILARITY:
            f.add("warn", _("назва відрізняється: у програмі «{name}»").format(name=rec.name))
        if row.mass_g is not None and rec.piece_mass_g:
            diff = abs(row.mass_g - rec.piece_mass_g) * HUNDRED / rec.piece_mass_g
            if diff > MASS_TOLERANCE_PCT:
                f.add(
                    "error",
                    _("маса {a} г, а в рецептурі {b} г").format(a=q(row.mass_g, 0), b=q(rec.piece_mass_g, 0)),
                )
        if row.composition:
            _check_composition(f, rec, row.composition)
        out.append(f)
    return out


def _check_composition(f: Finding, rec: Recipe, text: str) -> None:
    label = build(rec)
    hay = normalize(text)
    positions: list[tuple[str, int]] = []
    missing = []
    for p in label["composition"]:
        key = _key_word(p["name"])
        pos = hay.find(key) if key else -1
        if pos < 0:
            missing.append(p["name"])
            if p["allergen"]:
                f.add("error", _("не вказано складник з алергеном: {name}").format(name=p["name"]))
        else:
            positions.append((p["name"], pos))
    others = [m for m in missing if m not in {p["name"] for p in label["composition"] if p["allergen"]}]
    if others:
        f.add("warn", _("у складі немає: {names}").format(names=", ".join(others[:8])))
    for (a, pa), (b, pb) in itertools.pairwise(positions):
        if pb < pa:
            f.add("warn", _("порядок не за спаданням маси: «{b}» стоїть раніше за «{a}»").format(a=a, b=b))
            break


# ---- check by the data of 1C (without a barcode file) ----------------------------------------------------------

# Months of output that make a product «in production» for the check: older products are not checked.
ACTIVE_MONTHS = 3


def check_onec(today: date | None = None) -> list[Finding]:
    """Перевірка етикеток за даними 1С, без файлу штрихкодів: штрихкод (є, контрольна цифра, не повторюється
    в іншого виробу), маса 1 шт («Вес») і термін придатності («Срок годности» у додаткових властивостях).

    Перевіряються вироби з 1С, які не зняті з виробництва; якщо з 1С прийшов випуск — лише ті, що випускали за
    останні ACTIVE_MONTHS місяці (вироби кафе й замовні без штрихкоду теж потрапляють — це попередження).
    """
    today = today or date.today()
    qs = Recipe.objects.filter(scope="PRODUCTION", kind="PRODUCT").exclude(external_id="")
    qs = qs.exclude(status__in=("DISCONTINUED", "ARCHIVED"))
    if MonthlyOutput.objects.exists():
        since = (today.replace(day=1) - timedelta(days=31 * (ACTIVE_MONTHS - 1))).replace(day=1)
        produced = MonthlyOutput.objects.filter(month__gte=since, qty__gt=0).values("recipe_id")
        qs = qs.filter(pk__in=produced)
    recipes = list(qs.order_by("name"))
    by_ean: dict[str, list[Recipe]] = {}
    for r in recipes:
        if r.ean:
            by_ean.setdefault(r.ean, []).append(r)
    out = []
    for i, rec in enumerate(recipes, 1):
        f = Finding(i, rec.ean, rec.name, rec.id, rec.name)
        if not rec.ean:
            f.add("warn", _("у 1С не заповнено ЕАН"))
        elif not ean_valid(rec.ean):
            f.add("error", _("неправильна контрольна цифра штрихкоду"))
        others = [r.name for r in by_ean.get(rec.ean, []) if r.pk != rec.pk] if rec.ean else []
        if others:
            f.add("error", _("той самий штрихкод у «{names}»").format(names="», «".join(others[:3])))
        if not rec.piece_mass_g:
            f.add("warn", _("у 1С не заповнено вагу"))
        if not rec.shelf_life_hours:
            f.add("warn", _("у 1С не заповнено термін придатності"))
        out.append(f)
    return out
