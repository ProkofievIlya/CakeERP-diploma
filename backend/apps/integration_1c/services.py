"""Обмін з 1С підприємства (docs/1C.md).

Програма технолога працює поверх 1С: 1С — головна для номенклатури й цін, у 1С нічого не пишеться
автоматично. Розділи пакета: `items` (довідник ТМЦ: назва, вид, одиниця, код, група, EAN, вага, марка,
додаткові властивості — з них термін придатності), `prices` (регістр «Ціни номенклатури» за типами цін),
`receipts` (прибуткові накладні: ціна = сума без ПДВ / кількість), `norms` (регістр нормативів ТМЦ → чернетки
версій рецептур), `output` (випуск за місяць з регістру «Производство»). Пакет з `"dry_run": true` (тестова
копія бази) лише перевіряється. Зіставлення назв — matching.py.

Шляхи: 1С сама надсилає пакет (POST /api/integration/1c/push/ з токеном), програма забирає його з
HTTP-сервісу 1С (pull) або технолог завантажує файл. Файл технолога (xlsx) — import_workbook.

Дані — JSON (недовірений вхід не розбирається як XML: без XXE). Кожен запуск атомарний і журналюється;
перевірка робить усе й відкочує, тож звіт показує саме те, що змінив би справжній запуск.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.catalog.models import Ingredient, IngredientAlias, IngredientAnalog, Price
from apps.catalog.services import check_units
from apps.core import live
from apps.core.audit import log
from apps.core.cache import invalidate
from apps.core.exceptions import DomainError
from apps.core.models import User
from apps.core.rbac import MATRIX
from apps.core.services import notify
from apps.recipes.alerts import check_cost_rise
from apps.recipes.calc import net_of_vat, onec_norm, pack_unit_price
from apps.recipes.models import (
    DEFECT_SOURCES,
    MonthlyOutput,
    OnecCost,
    ProductDefect,
    ProductionFact,
    Recipe,
    RecipeLine,
    RecipeVersion,
    SalePrice,
)
from apps.recipes.selectors import DRAFTS_CACHE, MARGIN_CACHE

from . import compare, matching, props, workbook
from .models import ExchangeLog

FORMAT = "cakeerp-1c/1"
MAX_BYTES = 20 * 1024 * 1024
MAX_ERRORS = 5000  # the whole list of remarks of a real package (thousands of rows) stays readable in the log
UNITS = {"кг": "kg", "г": "g", "л": "l", "мл": "ml", "шт": "pcs", "м": "m"}
UNITS.update({v: v for v in UNITS.values()})
# Unit names as they are spelled in 1C catalogues (Ukrainian and Russian, full and short forms).
UNITS.update({
    "килограмм": "kg", "кілограм": "kg", "грамм": "g", "грам": "g", "гр": "g",
    "литр": "l", "літр": "l", "миллилитр": "ml", "мілілітр": "ml",
    "штука": "pcs", "штук": "pcs", "упаковка": "pcs", "упак": "pcs", "уп": "pcs", "рулон": "pcs", "рул": "pcs",
    "метр": "m", "пог. м": "m", "пог.м": "m", "м.п": "m",
    # counted units of 1C catalogues: the item is counted in them like in pieces (a price is per one of them)
    "пара": "pcs", "комплект": "pcs", "компл": "pcs", "к-т": "pcs", "набір": "pcs", "набор": "pcs",
    "пачка": "pcs", "пач": "pcs", "лист": "pcs", "аркуш": "pcs", "блок": "pcs", "ящик": "pcs", "коробка": "pcs",
    "кор": "pcs", "банка": "pcs", "пляшка": "pcs", "бутылка": "pcs", "мішок": "pcs", "мешок": "pcs",
})  # fmt: skip


def item_unit(raw: object) -> str | None:
    """Одиниця ТМЦ з 1С → одиниця програми; None — такої назви програма не знає."""
    return UNITS.get(str(raw or "кг").strip().lower().rstrip("."))


SECTIONS = (
    "items", "prices", "receipts", "norm_products", "norms", "output", "sale_prices",
    "facts", "defects", "onec_costs", "stock", "analogs",
)  # fmt: skip
OUTPUT_UNITS = {"кг": "kg", "kg": "kg", "шт": "pcs", "pcs": "pcs", "штука": "pcs", "килограмм": "kg", "кілограм": "kg"}
NORM_UNITS = {"кг": "kg", "kg": "kg", "шт": "pcs", "pcs": "pcs"}


class _DryRun(Exception):
    pass


@dataclass
class Result:
    stats: dict[str, Counter] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    _seen: set[str] = field(default_factory=set, repr=False)  # texts of remarks already counted
    priced: set[int] = field(default_factory=set)  # ingredients with new or changed prices: their units are checked
    progress: live.ExchangeProgress | None = None  # live progress for the "Exchange with 1C" page (WebSocket)

    def step(self, section: str, done: int, total: int) -> None:
        if self.progress is not None:
            self.progress.step(section, done, total)

    def count(self, section: str, what: str, n: int = 1) -> None:
        self.stats.setdefault(section, Counter())[what] += n

    def error(self, section: str, msg: str) -> None:
        """Зауваження обміну. Однаковий текст (напр. той самий НФ у багатьох рядках) зберігається один раз."""
        if msg in self._seen:
            return
        self._seen.add(msg)
        self.count(section, "errors")
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(msg)

    def as_json(self) -> dict[str, dict[str, int]]:
        return {k: dict(v) for k, v in self.stats.items()}


def _dec(v: Any) -> Decimal:
    try:
        d = Decimal(str(v).replace(",", ".").replace("\xa0", "").replace(" ", ""))
    except (InvalidOperation, ValueError) as e:
        raise ValueError(_("не число: {v!r}").format(v=v)) from e
    if not d.is_finite():
        raise ValueError(_("не число: {v!r}").format(v=v))
    return d


def _guid(row: dict, key: str = "guid") -> str:
    g = str(row.get(key) or "").strip()
    if not g or len(g) > 64:
        raise ValueError(_("немає або невірний {key}").format(key=key))
    return g


def parse(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BYTES:
        raise DomainError(_("Файл більший за {MAX_BYTES} МБ.").format(MAX_BYTES=MAX_BYTES // 1024 // 1024))
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise DomainError(_("Файл не є JSON у UTF-8: {e}").format(e=e)) from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise DomainError(
            _("Невідомий формат файлу: очікується «format»: «{FORMAT}» (див. docs/1C.md).").format(FORMAT=FORMAT)
        )
    for key in SECTIONS:
        if not isinstance(data.get(key, []), list):
            raise DomainError(_("«{key}» має бути списком.").format(key=key))
    return data


# ---- import sections ------------------------------------------------------------------------------------------


def _obj(row: Any) -> dict:
    """Рядок розділу має бути JSON-об'єктом; будь-що інше — помилка цього рядка, а не файлу."""
    if not isinstance(row, dict):
        raise ValueError(_("рядок має бути об'єктом {...}"))
    return row


def _items(rows: list[dict], res: Result) -> list[tuple[dict, str, str]]:
    """Сировина й пакування; вироби повертаються окремо — їх застосовують після нормативів, які можуть
    створити рецептуру виробу в тому самому пакеті."""
    S = "items"
    products: list[tuple[dict, str, str]] = []
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            guid, name = _guid(row), str(row.get("name") or "").strip()[:255]
            if not name:
                raise ValueError(_("немає найменування"))
            kind = row.get("kind", "RAW")
            if kind == "PRODUCT":
                products.append((row, guid, name))
                continue
            if kind not in ("RAW", "PACK"):
                raise ValueError(_("невідомий вид «{kind}»").format(kind=kind))
            semi = _recipe_by_guid(guid)
            if semi is not None:  # a semi-finished product with its own norms: a recipe, not raw material
                if matching.rename_recipe(semi, name):
                    res.count(S, "renamed")
                # a discontinued product lies outside «Готова продукція» and comes as raw material
                if changed_card := _product_card(semi, row, res):
                    semi.save(update_fields=[*changed_card, "updated_at"])
                res.count(S, "semis")
                continue
            known = item_unit(row.get("unit"))
            unknown_unit = known is None
            unit = known or "pcs"  # still needed for prices and norms: kept, the technologist fixes the card
            extra = _item_extra(row)
            if extra.get("ean") and not extra["ean"].isdigit() and (lead := _LEAD_EAN.match(extra["ean"])):
                extra["ean"] = lead.group(1)  # «4820000363846 БОКС»: the code itself is there, the rest is a note
            if extra.get("ean") and not extra["ean"].isdigit():
                res.error(S, _("ТМЦ, рядок {i}: штрихкод «{ean}» не з цифр, пропущено («{name}»)")
                          .format(i=i, ean=extra["ean"], name=name))  # fmt: skip
                del extra["ean"]
            ing = Ingredient.objects.filter(external_id=guid).first()
            if ing is None:
                ing = _unlinked(name)
                if ing is not None:
                    res.count(S, "linked")
            # reported once, when the card is created or its unit changes: the hourly exchange sends the whole
            # catalogue again, and the same remark every hour would hide new ones
            if unknown_unit and (ing is None or ing.unit != unit):
                res.error(S, _("ТМЦ, рядок {i}: невідома одиниця «{unit}», прийнято як шт — перевірте картку «{name}»")
                          .format(i=i, unit=row.get("unit"), name=name))  # fmt: skip
            if ing is None:
                ing = Ingredient.objects.create(name=name, kind=kind, unit=unit, external_id=guid, **extra)
                matching.remember_alias(ing, name, "1C", confirmed=True)
                res.count(S, "created")
                continue
            changed = []
            for f, v in (("name", name), ("kind", kind), ("unit", unit), ("external_id", guid), *extra.items()):
                if getattr(ing, f) != v:
                    setattr(ing, f, v)
                    changed.append(f)
            if "name" in changed:
                matching.remember_alias(ing, name, "1C", confirmed=True)
                res.count(S, "renamed")
            if changed:
                ing.save(update_fields=[*changed, "updated_at"])
                res.count(S, "updated")
            else:
                res.count(S, "unchanged")
        except ValueError as e:
            res.error(S, _("ТМЦ, рядок {i}: {e}").format(i=i, e=e))
    return products


def _recipe_by_guid(guid: str) -> Recipe | None:
    return Recipe.objects.filter(external_id=guid, scope="PRODUCTION").first()


def _unlinked(name: str) -> Ingredient | None:
    """Запис без GUID для назви з 1С: за підтвердженим синонімом, далі за точною назвою (кроки 2–3)."""
    ing = matching.find_by_alias(name)
    if ing is not None and not ing.external_id:
        return ing
    return Ingredient.objects.filter(external_id="", name__iexact=name).first()


# Штрихкод на початку поля ЕАН, за яким іде не цифра (пробіл, слово): EAN-8, UPC-A, EAN-13, GTIN-14.
_LEAD_EAN = re.compile(r"^(\d{8}|\d{12,14})(?=\D)")


def _item_extra(row: dict) -> dict[str, Any]:
    """Необов'язкові поля ТМЦ: присутні в рядку — оновлюються (порожній рядок очищає)."""
    extra: dict[str, Any] = {}
    for key, f in (("code", "code_1c"), ("group", "group_1c"), ("ean", "ean")):
        if key in row:
            extra[f] = str(row.get(key) or "").strip()[: (32 if f == "ean" else 255 if f == "group_1c" else 64)]
    if row.get("shelf_life_days") not in (None, ""):
        days = _dec(row["shelf_life_days"])
        if days < 0:
            raise ValueError(_("від'ємний термін придатності"))
        extra["shelf_life_days"] = int(days)
    elif (hours := props.shelf_life_hours(props.props_dict(row.get("props")))) is not None:
        extra["shelf_life_days"] = max(1, (hours + 23) // 24)  # «Срок годности» among additional properties
    return extra


def _product(row: dict, guid: str, name: str, res: Result) -> None:
    """Вироби створюють технологи в програмі: 1С лише зв'язує їх і дає ціну продажу."""
    rec = Recipe.objects.filter(external_id=guid, scope="PRODUCTION").first()
    if rec is None:
        rec = Recipe.objects.filter(external_id="", name__iexact=name, kind="PRODUCT", scope="PRODUCTION").first()
        if rec is None:
            res.count("products", "no_recipe")
            return
        rec.external_id = guid
        res.count("products", "linked")
    if matching.rename_recipe(rec, name):
        res.count("products", "renamed")
    price = row.get("price_sale")
    if price not in (None, ""):
        p = _dec(price)
        if p < 0:
            raise ValueError(_("«{name}»: від'ємна ціна продажу").format(name=name))
        rec.actual_price = p.quantize(Decimal("0.0001"))
    ean = str(row.get("ean") or "").strip()[:32]
    if ean and not ean.isdigit() and (lead := _LEAD_EAN.match(ean)):
        ean = lead.group(1)  # «4820000363846 БОКС»: the code itself is there, the rest is a note
    if ean and not ean.isdigit():
        raise ValueError(_("штрихкод має містити лише цифри: «{ean}»").format(ean=ean))
    if ean:
        rec.ean = ean
    fields = ["external_id", "actual_price", "ean", "updated_at"]
    fields += _product_card(rec, row, res)
    rec.save(update_fields=fields)
    res.count("products", "updated")


def _product_card(rec: Recipe, row: dict, res: Result) -> list[str]:
    """Дані картки виробу з довідника ТМЦ 1С: марка (лінійка), група (мережа СТМ), додаткові властивості й з них
    термін придатності, нормативний документ і температура зберігання, маса 1 шт (реквізит «Вес», якщо маси ще
    немає) і «Знято з виробництва» (група ТМЦ на будь-якому рівні). Повертає змінені поля."""
    changed: list[str] = []
    if "brand" in row:
        brand = str(row.get("brand") or "").strip()[:255]
        if rec.brand != brand:
            rec.brand = brand
            changed.append("brand")
    if "props" in row:
        values = props.props_dict(row.get("props"))
        if rec.onec_props != values:
            rec.onec_props = values
            changed.append("onec_props")
        hours = props.shelf_life_hours(values)
        if hours is not None and rec.shelf_life_hours != hours:
            rec.shelf_life_hours = hours
            changed.append("shelf_life_hours")
            res.count("products", "shelf_life")
        doc = props.normative_doc(values)
        if doc and rec.normative_doc != doc:
            rec.normative_doc = doc
            changed.append("normative_doc")
        storage = props.storage_text(values)
        if storage and not rec.storage:  # the technologist's own wording is kept
            rec.storage = storage
            changed.append("storage")
    if "group" in row:
        group = str(row.get("group") or "").strip()[:255]
        if rec.group_1c != group:
            rec.group_1c = group
            changed.append("group_1c")
    mass = row.get("mass_kg")
    if mass not in (None, "") and rec.piece_mass_g is None and item_unit(row.get("unit")) == "pcs":
        grams = _dec(mass) * 1000
        if grams > 0:
            rec.piece_mass_g = grams.quantize(Decimal("0.001"))
            changed.append("piece_mass_g")
    if "group_path" in row:
        off = props.discontinued(str(row.get("group_path") or ""))
        if off and rec.status in ("ACTIVE", "SEASONAL"):
            rec.status = "DISCONTINUED"
            changed.append("status")
            res.count("products", "discontinued")
        elif not off and rec.status == "DISCONTINUED":
            rec.status = "ACTIVE"  # 1C is the master: an item moved out of the group is produced again
            changed.append("status")
    return changed


def _receipts(rows: list[dict[str, Any]], res: Result, user: User | None) -> None:
    S = "prices"
    for i, row in enumerate(rows, 1):
        res.step("receipts", i, len(rows))
        try:
            row = _obj(row)
            number = str(row.get("number") or "").strip()[:64]
            on = date.fromisoformat(str(row.get("date"))[:10])
            sup = str(row.get("supplier") or "").strip()[:255]
            for j, ln in enumerate(row.get("lines") or [], 1):
                try:
                    ln = _obj(ln)
                    ing = Ingredient.objects.filter(external_id=_guid(ln, "item_guid")).first()
                    if ing is None and _recipe_by_guid(_guid(ln, "item_guid")) is not None:
                        res.count(S, "semis")  # the cost of a semi comes from its recipe
                        continue
                    if ing is None:
                        raise ValueError(_("ТМЦ {item_guid} не завантажено").format(item_guid=ln.get("item_guid")))
                    qty, total = _dec(ln.get("qty")), _dec(ln.get("sum"))
                    if qty <= 0 or total < 0:
                        raise ValueError(_("кількість ≤ 0 або сума < 0"))
                    doc = f"1С {number}"  # dedup key of prices: not translated
                    if Price.objects.filter(ingredient=ing, date=on, supplier=sup, source="1C", doc=doc).exists():
                        res.count(S, "unchanged")
                        continue
                    price = (total / qty).quantize(Decimal("0.0001"))  # the receipt quantity is in the base unit
                    Price.objects.create(
                        ingredient=ing, date=on, supplier=sup, price=price, source_price=price,
                        source="1C", doc=doc, created_by=user,
                    )  # fmt: skip
                    res.priced.add(ing.pk)
                    res.count(S, "created")
                except ValueError as e:
                    res.error(S, _("Надходження {number}, рядок {j}: {e}").format(number=number, j=j, e=e))
        except ValueError as e:
            res.error(S, _("Надходження, документ {i}: {e}").format(i=i, e=e))


def _output(rows: list[dict[str, Any]], res: Result) -> None:
    """Випуск за місяць (обороти регістру «Производство»): місяць виробу перезаписується цілком."""
    S = "output"
    recipes: dict[str, Recipe | None] = {}
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            guid = _guid(row, "product_guid")
            if guid not in recipes:
                recipes[guid] = _recipe_by_guid(guid)
            rec = recipes[guid]
            if rec is None:
                res.count(S, "no_recipe")  # a product without norms (goods for resale): not a recipe
                continue
            month = date.fromisoformat(str(row.get("month") or "")[:7] + "-01")
            unit = OUTPUT_UNITS.get(str(row.get("unit") or "").strip().lower().rstrip("."))
            if unit is None:
                raise ValueError(_("невідома одиниця «{unit}»").format(unit=row.get("unit")))
            qty = _dec(row.get("qty")).quantize(Decimal("0.001"))
            old = MonthlyOutput.objects.filter(recipe=rec, month=month).first()
            if old is None:
                MonthlyOutput.objects.create(recipe=rec, month=month, qty=qty, unit=unit)
                res.count(S, "created")
            elif old.qty != qty or old.unit != unit:
                old.qty, old.unit = qty, unit
                old.save(update_fields=["qty", "unit", "updated_at"])
                res.count(S, "updated")
            else:
                res.count(S, "unchanged")
        except ValueError as e:
            res.error(S, _("Випуск, рядок {i}: {e}").format(i=i, e=e))


def _opt_dec(v: Any) -> Decimal | None:
    return None if v in (None, "") else _dec(v)


def _month(row: dict) -> date:
    return date.fromisoformat(str(row.get("month") or "")[:7] + "-01")


class _Lookup:
    """Пошук виробів і ТМЦ за GUID 1С з кешем на пакет (без N+1 у великих розділах нічного обміну)."""

    def __init__(self) -> None:
        self.recipes: dict[str, Recipe | None] = {}
        self.items: dict[str, Ingredient | None] = {}

    def recipe(self, guid: str) -> Recipe | None:
        if guid not in self.recipes:
            self.recipes[guid] = _recipe_by_guid(guid)
        return self.recipes[guid]

    def item(self, guid: str) -> Ingredient | None:
        if guid not in self.items:
            self.items[guid] = Ingredient.objects.filter(external_id=guid).first()
        return self.items[guid]


def _upsert(model: Any, keys: dict[str, Any], values: dict[str, Any]) -> str:
    """Створити або оновити рядок; повертає лічильник журналу: created, updated чи unchanged."""
    old = model.objects.filter(**keys).first()
    if old is None:
        model.objects.create(**keys, **values)
        return "created"
    changed = [f for f, v in values.items() if getattr(old, f) != v]
    if not changed:
        return "unchanged"
    for f in changed:
        setattr(old, f, values[f])
    old.save(update_fields=[*changed, "updated_at"])
    return "updated"


def _facts(rows: list[dict[str, Any]], res: Result, look: _Lookup) -> None:
    """Норма й факт витрат складників на виріб за місяць («Приемный ГПиП», таблиця «Товар»)."""
    S = "facts"
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            rec = look.recipe(_guid(row, "product_guid"))
            if rec is None:
                res.count(S, "no_recipe")
                continue
            guid = _guid(row, "item_guid")
            qty = _dec(row.get("qty")).quantize(Decimal("0.001"))
            values = {
                "item_name": str(row.get("item_name") or "")[:255],
                "ingredient": look.item(guid),
                "semi": look.recipe(guid),
                "unit": str(row.get("unit") or "").strip().lower()[:16],
                "qty": qty,
                **{
                    f: (None if (v := _opt_dec(row.get(f))) is None else v.quantize(Decimal("0.001")))
                    for f in ("norm_qty", "waste_qty", "defect_qty")
                },
            }
            res.count(S, _upsert(ProductionFact, {"recipe": rec, "month": _month(row), "item_guid": guid}, values))
        except ValueError as e:
            res.error(S, _("Факт витрат, рядок {i}: {e}").format(i=i, e=e))


def _defects(rows: list[dict[str, Any]], res: Result, look: _Lookup) -> None:
    """Брак виробу за місяць з причиною: брак у виробництві й списання готової продукції."""
    S = "defects"
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            rec = look.recipe(_guid(row, "product_guid"))
            if rec is None:
                res.count(S, "no_recipe")
                continue
            source = str(row.get("source") or "").upper()
            if source not in DEFECT_SOURCES:
                raise ValueError(_("невідоме джерело «{source}»").format(source=row.get("source")))
            keys = {
                "recipe": rec, "month": _month(row), "source": source,
                "reason": str(row.get("reason") or "").strip()[:255],
            }  # fmt: skip
            out = _opt_dec(row.get("output_qty"))
            values = {
                "qty": _dec(row.get("qty")).quantize(Decimal("0.001")),
                "output_qty": None if out is None else out.quantize(Decimal("0.001")),
            }
            res.count(S, _upsert(ProductDefect, keys, values))
        except ValueError as e:
            res.error(S, _("Брак, рядок {i}: {e}").format(i=i, e=e))


def _onec_costs(rows: list[dict[str, Any]], res: Result, look: _Lookup) -> None:
    """Собівартість виробу за місяць, як її рахує 1С: суми за місяць діляться на випуск (на одиницю виробу)."""
    S = "onec_costs"
    q4 = Decimal("0.0001")
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            rec = look.recipe(_guid(row, "product_guid"))
            if rec is None:
                res.count(S, "no_recipe")
                continue
            qty = _dec(row.get("qty"))
            if qty <= 0:
                res.count(S, "no_output")
                continue

            def per_unit(key: str, qty: Decimal = qty, row: dict = row) -> Decimal | None:
                v = _opt_dec(row.get(key))
                return None if v is None else (v / qty).quantize(q4)

            raw_unit = str(row.get("unit") or "").strip().lower().rstrip(".")
            values = {
                "unit": OUTPUT_UNITS.get(raw_unit, raw_unit)[:16],
                "qty": qty.quantize(Decimal("0.001")),
                "unit_cost": per_unit("sum"),
                "materials": per_unit("materials"),
                "labour": per_unit("labour"),
                "energy": per_unit("energy"),
                "variable": per_unit("variable"),
                "fixed": per_unit("fixed"),
            }
            res.count(S, _upsert(OnecCost, {"recipe": rec, "month": _month(row)}, values))
        except ValueError as e:
            res.error(S, _("Собівартість 1С, рядок {i}: {e}").format(i=i, e=e))


def _stock(rows: list[dict[str, Any]], res: Result, look: _Lookup) -> None:
    """Залишок сировини на всіх складах 1С (регістр «Остатки», нічний зріз)."""
    S = "stock"
    now = timezone.now()
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            ing = look.item(_guid(row, "item_guid"))
            if ing is None:
                res.count(S, "no_item")  # products and semis are not stock of raw materials
                continue
            ing.stock_qty, ing.stock_at = _dec(row.get("qty")).quantize(Decimal("0.001")), now
            ing.save(update_fields=["stock_qty", "stock_at", "updated_at"])
            res.count(S, "updated")
        except ValueError as e:
            res.error(S, _("Залишок, рядок {i}: {e}").format(i=i, e=e))


def _analogs(rows: list[dict[str, Any]], res: Result, look: _Lookup) -> None:
    """Замінники сировини (регістр «Аналоги номенклатуры»): чим замінити ТМЦ і в якій пропорції."""
    S = "analogs"
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            ing, analog = look.item(_guid(row, "item_guid")), look.item(_guid(row, "analog_guid"))
            if ing is None or analog is None:
                res.count(S, "no_item")
                continue
            prio = _opt_dec(row.get("priority"))
            keys = {"ingredient": ing, "analog": analog, "product_guid": str(row.get("product_guid") or "")[:64]}
            values = {
                "product_name": str(row.get("product_name") or "")[:255],
                "qty": _opt_dec(row.get("qty")),
                "analog_qty": _opt_dec(row.get("analog_qty")),
                "priority": None if prio is None else int(prio),
                "waste_pct": _opt_dec(row.get("waste_pct")),
            }
            res.count(S, _upsert(IngredientAnalog, keys, values))
        except ValueError as e:
            res.error(S, _("Замінник, рядок {i}: {e}").format(i=i, e=e))


# price type of «Цена реализации» from the item card (stored data: not translated)
CARD_PRICE_TYPE = "Ціна реалізації (картка ТМЦ)"


def _sale_prices(rows: list[dict[str, Any]], res: Result) -> set[int]:
    """Ціни продажу виробів (регістр «Цены номенклатуры», вироби з нормативами): історія за типами цін.

    Повертає рецептури, чиї ціни змінилися: їм перераховується основна ціна продажу (refresh_sale_prices)."""
    S = "sale_prices"
    touched: set[int] = set()
    recipes: dict[str, Recipe | None] = {}
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            guid = _guid(row, "item_guid")
            if guid not in recipes:
                recipes[guid] = _recipe_by_guid(guid)
            rec = recipes[guid]
            if rec is None:
                res.count(S, "no_recipe")  # goods for resale or a product the technologists have not made yet
                continue
            price_type = str(row.get("price_type") or "").strip()[:100]
            if not price_type:
                raise ValueError(_("не вказано тип ціни"))
            on = date.fromisoformat(str(row.get("date"))[:10])
            price = _dec(row.get("price"))
            if price < 0:
                raise ValueError(_("від'ємна ціна"))
            price = price.quantize(Decimal("0.0001"))
            raw_unit = str(row.get("unit") or "").strip().lower().rstrip(".")
            unit = OUTPUT_UNITS.get(raw_unit, "") if raw_unit else ""
            if raw_unit and not unit:
                raise ValueError(_("невідома одиниця «{unit}»").format(unit=row.get("unit")))
            vat = bool(row.get("vat_included"))
            old = SalePrice.objects.filter(recipe=rec, price_type=price_type, date=on).first()
            prev = (
                old
                or SalePrice.objects.filter(recipe=rec, price_type=price_type, date__lt=on).order_by("-date").first()
            )
            if old is None and prev is not None and (prev.price, prev.unit, prev.vat_included) == (price, unit, vat):
                res.count(S, "unchanged")  # the card price of an item comes every day with today's date
                continue
            if old is None:
                SalePrice.objects.create(
                    recipe=rec, price_type=price_type, date=on, price=price, unit=unit, vat_included=vat
                )
                res.count(S, "created")
            elif (old.price, old.unit, old.vat_included) != (price, unit, vat):
                old.price, old.unit, old.vat_included = price, unit, vat
                old.save(update_fields=["price", "unit", "vat_included", "updated_at"])
                res.count(S, "updated")
            else:
                res.count(S, "unchanged")
                continue
            touched.add(rec.pk)
        except ValueError as e:
            res.error(S, _("Ціна продажу, рядок {i}: {e}").format(i=i, e=e))
    return touched


def sale_type_priority() -> list[str]:
    """Типи цін продажу за пріоритетом: ONEC_SALE_PRICE_TYPES, далі — за кількістю виробів з цим типом (§28)."""
    listed = [t.strip() for t in settings.ONEC_SALE_PRICE_TYPES.split(",") if t.strip()]
    counts = Counter(
        SalePrice.objects.values_list("price_type", "recipe_id").distinct().values_list("price_type", flat=True)
    )
    ranked = sorted(counts, key=lambda t: (-counts[t], t))
    low = {t.lower() for t in listed}
    rest = [t for t in ranked if t.lower() not in low]
    # «Ціна реалізації» from the item card is a fallback: price types of the register go first unless listed
    rest.sort(key=lambda t: t == CARD_PRICE_TYPE)
    return listed + rest


def refresh_sale_prices(recipe_ids: set[int]) -> int:
    """Основна ціна продажу виробу (`actual_price`) — остання ціна першого за пріоритетом типу, що є у виробу.

    Викликається для виробів, чиї ціни в 1С змінилися: ціна, введена технологом вручну, лишається до наступної
    зміни ціни продажу виробу в 1С. Повертає, скільки виробів змінено."""
    if not recipe_ids:
        return 0
    order = {t.lower(): n for n, t in enumerate(sale_type_priority())}
    latest: dict[int, dict[str, SalePrice]] = {}
    for sp in SalePrice.objects.filter(recipe_id__in=recipe_ids).order_by("recipe_id", "price_type", "-date"):
        latest.setdefault(sp.recipe_id, {}).setdefault(sp.price_type, sp)
    changed = 0
    for rec in Recipe.objects.filter(pk__in=list(latest)):
        best = min(
            latest[rec.pk].values(), key=lambda sp: (order.get(sp.price_type.lower(), len(order)), sp.price_type)
        )
        net = net_of_vat(best.price, best.vat_included, Decimal(settings.ONEC_VAT_PCT))
        new = (net.quantize(Decimal("0.0001")) if net is not None else None, best.price_type, best.date, best.unit)
        if (rec.actual_price, rec.actual_price_type, rec.actual_price_date, rec.actual_price_unit) == new:
            continue
        rec.actual_price, rec.actual_price_type, rec.actual_price_date, rec.actual_price_unit = new
        rec.save(
            update_fields=["actual_price", "actual_price_type", "actual_price_date", "actual_price_unit", "updated_at"]
        )
        changed += 1
    return changed


def _purchase_type(price_type: str) -> bool:
    allowed = [t.strip().lower() for t in settings.ONEC_PRICE_TYPES.split(",") if t.strip()]
    return not allowed or price_type.lower() in allowed


def _prices(rows: list[dict[str, Any]], res: Result, user: User | None) -> None:
    """Регістр «Ціни номенклатури»: беруться лише закупівельні типи цін (ONEC_PRICE_TYPES)."""
    S = "prices"
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            row = _obj(row)
            price_type = str(row.get("price_type") or "").strip()[:100]
            if not _purchase_type(price_type):
                res.count(S, "skipped")
                continue
            ing = Ingredient.objects.filter(external_id=_guid(row, "item_guid")).first()
            if ing is None and _recipe_by_guid(_guid(row, "item_guid")) is not None:
                res.count(S, "semis")  # the cost of a semi comes from its recipe
                continue
            if ing is None:
                raise ValueError(_("ТМЦ {item_guid} не завантажено").format(item_guid=row.get("item_guid")))
            on = date.fromisoformat(str(row.get("date"))[:10])
            price = _dec(row.get("price"))
            if price < 0:
                raise ValueError(_("від'ємна ціна"))
            doc = f"1С ціна: {price_type}" if price_type else "1С ціна"  # dedup key of prices: not translated
            price = price.quantize(Decimal("0.0001"))
            raw_unit = str(row.get("unit") or "").strip()[:32]
            # a price set in 1C for another unit (kg for an item counted in pieces, an unknown unit) is checked
            check = "UNIT" if raw_unit and item_unit(raw_unit) != ing.unit else ""
            old = Price.objects.filter(ingredient=ing, date=on, source="1C", doc=doc).first()
            if old is not None:
                # compared with the price in 1C: a price recalculated by the technologist is not overwritten
                src = old.source_price if old.source_price is not None else old.price
                if src == price and old.unit == raw_unit:
                    res.count(S, "unchanged")
                    continue
                old.source_price, old.unit = price, raw_unit
                old.price = pack_unit_price(price, old.pack_qty).quantize(Decimal("0.0001")) if old.pack_qty else price
                if not old.unit_confirmed:
                    old.unit_check = check
                old.save(update_fields=["price", "source_price", "unit", "unit_check", "updated_at"])
                res.priced.add(ing.pk)
                res.count(S, "updated")
                continue
            Price.objects.create(
                ingredient=ing, date=on, price=price, source_price=price, unit=raw_unit, unit_check=check,
                source="1C", doc=doc, created_by=user,
            )  # fmt: skip
            res.priced.add(ing.pk)
            res.count(S, "created")
        except ValueError as e:
            res.error(S, _("Ціна, рядок {i}: {e}").format(i=i, e=e))


def _composition(version: RecipeVersion | None) -> list[tuple[Any, ...]]:
    if version is None:
        return []
    return sorted(
        (ln.type, ln.ingredient_id, ln.semi_id, ln.qty.normalize(), ln.unit, ln.waste_pct) for ln in version.lines.all()
    )


def save_draft(
    recipe: Recipe, yield_g: Decimal, lines: list[dict[str, Any]], comment: str, user: User | None
) -> RecipeVersion | None:
    """Нова чернетка версії, якщо склад відрізняється від останньої версії; None — без змін.

    Затверджені версії не чіпаються: технолог перевіряє чернетку й подає її на погодження.
    """
    last = recipe.versions.order_by("-no").first()
    new = sorted(
        (ln["type"], getattr(ln.get("ingredient"), "pk", None), getattr(ln.get("semi"), "pk", None),
         ln["qty"].normalize(), ln["unit"], ln.get("waste_pct"))
        for ln in lines
    )  # fmt: skip
    if last is not None and new == _composition(last) and last.yield_g == yield_g:
        return None
    version = RecipeVersion.objects.create(
        recipe=recipe, no=(last.no + 1) if last else 1, yield_g=yield_g, comment=comment, created_by=user
    )
    RecipeLine.objects.bulk_create(RecipeLine(version=version, pos=i, **ln) for i, ln in enumerate(lines, 1))
    if user is not None:
        log(user, version, "create", after={"source": comment})
    return version


def _norm_line(ln: dict) -> dict[str, Any]:
    guid = _guid(ln, "item_guid")
    coef, formula_qty, waste = ln.get("coefficient"), ln.get("formula_qty"), ln.get("waste_pct")
    gross, waste_dec = onec_norm(
        _dec(ln.get("qty")),
        _dec(coef) if coef not in (None, "") else None,
        _dec(formula_qty) if formula_qty not in (None, "") else None,
        _dec(waste) if waste not in (None, "") else None,
    )
    if gross <= 0:
        raise ValueError(_("норма ≤ 0 для {item_guid}").format(item_guid=guid))
    qty = gross
    waste_pct = waste_dec.quantize(Decimal("0.0001")) if waste_dec is not None else None
    semi = _recipe_by_guid(guid)
    if semi is not None:
        item = Ingredient.all_objects.filter(external_id=guid).first()
        if item is not None and item.unit == "pcs":  # a semi counted in pieces in 1C: the norm is in pieces
            mass = semi.piece_mass_g or item.unit_mass_g
            if not mass:
                raise ValueError(_("«{name}»: невідома маса 1 шт напівфабрикату").format(name=semi.name))
            grams = qty * mass
        else:
            grams = qty * 1000
        if semi.kind != "SEMI":  # used as a component: it is a semi-finished product
            semi.kind = "SEMI"
            semi.save(update_fields=["kind", "updated_at"])
        return {"type": "SEMI", "semi": semi, "qty": grams.quantize(Decimal("0.001")), "unit": "g",
                "waste_pct": waste_pct}  # fmt: skip
    ing = Ingredient.objects.filter(external_id=guid).first()
    if ing is None:
        raise ValueError(_("ТМЦ {item_guid} не завантажено").format(item_guid=guid))
    if ing.unit in ("pcs", "m"):  # counted units (pieces, metres of film): the norm stays in units of the item
        return {"type": ing.kind, "ingredient": ing, "qty": qty.quantize(Decimal("0.001")), "unit": "pcs",
                "waste_pct": waste_pct}  # fmt: skip
    grams_per_unit = ing.grams_per_unit()
    if grams_per_unit is None:
        raise ValueError(_("«{name}»: невідома маса одиниці").format(name=ing.name))
    return {"type": ing.kind, "ingredient": ing, "qty": (qty * grams_per_unit).quantize(Decimal("0.001")),
            "unit": "g", "waste_pct": waste_pct}  # fmt: skip


def _norm_recipe(row: dict, res: Result, user: User | None) -> Recipe:
    guid = _guid(row, "product_guid")
    name = str(row.get("product_name") or "").strip()[:255]
    kind = row.get("product_kind", "PRODUCT")
    if kind not in ("PRODUCT", "SEMI"):
        raise ValueError(_("невідомий вид продукції «{kind}»").format(kind=kind))
    rec = _recipe_by_guid(guid)
    if rec is not None and name and matching.rename_recipe(rec, name):
        res.count("norms", "renamed")
    if rec is None and name:
        rec = Recipe.objects.filter(external_id="", name__iexact=name, scope="PRODUCTION").first()
        if rec is not None:
            rec.external_id = guid
            rec.save(update_fields=["external_id", "updated_at"])
            res.count("norms", "linked")
    if rec is None:
        if not name:
            raise ValueError(_("немає найменування продукції"))
        rec = Recipe.objects.create(kind=kind, name=name, external_id=guid, origin="1С", created_by=user)
        matching.remember_recipe_alias(rec, name, "1C", confirmed=True)
        res.count("norms", "recipes_created")
    return rec


def _norm_products(rows: list[dict[str, Any]], res: Result, user: User | None) -> None:
    """Перелік продукцій з нормативами без складу: 1С надсилає нормативи порціями, тож рецептури всіх продукцій
    створюються наперед і напівфабрикат знаходиться, навіть якщо його норматив прийде в пізнішому пакеті."""
    for i, row in enumerate(rows, 1):
        try:
            _norm_recipe(_obj(row), res, user)
        except ValueError as e:
            res.error("norms", _("Продукція з нормативом, рядок {i}: {e}").format(i=i, e=e))


def _norms(rows: list[dict[str, Any]], res: Result, user: User | None) -> None:
    """Регістр нормативів ТМЦ: норма — на 1 од. продукції (кг або шт) в базових одиницях складових.

    Прохід 1 — рецептури всіх продукцій пакета (за GUID 1С, потім за точною назвою; немає — створюємо), щоб
    напівфабрикат знаходився незалежно від порядку рядків. Прохід 2 — склад іде в нову чернетку, лише якщо
    відрізняється від останньої версії (повторне надсилання нічого не дублює).
    """
    S = "norms"
    recipes: dict[int, Recipe] = {}
    for i, row in enumerate(rows, 1):
        res.step(S, i, len(rows))
        try:
            recipes[i] = _norm_recipe(_obj(row), res, user)
        except ValueError as e:
            res.error(S, _("Норматив, рядок {i}: {e}").format(i=i, e=e))
    for i, row in enumerate(rows, 1):
        rec = recipes.get(i)
        if rec is None:
            continue
        try:
            unit = NORM_UNITS.get(str(row.get("unit") or "кг").strip().lower())
            if unit is None:
                raise ValueError(_("невідома одиниця «{unit}»").format(unit=row.get("unit")))
            on = date.fromisoformat(str(row.get("date"))[:10])
            raw_lines = row.get("lines") or []
            if not isinstance(raw_lines, list) or not raw_lines:
                raise ValueError(_("немає рядків нормативу"))
            lines = [_norm_line(_obj(ln)) for ln in raw_lines]
            if any(ln.get("semi") is not None and ln["semi"].pk == rec.pk for ln in lines):
                raise ValueError(_("«{name}» містить саму себе").format(name=rec.name))
            if unit == "kg":
                yield_g = Decimal(1000)
            else:
                piece = _dec(row.get("piece_mass_kg") or 0) * 1000
                grams = sum((ln["qty"] for ln in lines if ln["unit"] == "g" and ln["type"] != "PACK"), Decimal(0))
                yield_g = (piece or grams).quantize(Decimal("0.001"))
                if yield_g <= 0:
                    raise ValueError(_("«{name}»: невідома маса 1 шт").format(name=rec.name))
                rec.piece_mass_g, rec.pcs_per_batch = yield_g, Decimal(1)
                rec.save(update_fields=["piece_mass_g", "pcs_per_batch", "updated_at"])
            comment = f"Нормативи 1С від {on:%d.%m.%Y}"  # stored: always in the main language
            if save_draft(rec, yield_g, lines, comment, user) is None:
                res.count(S, "unchanged")
            else:
                res.count(S, "drafts")
        except ValueError as e:
            res.error(S, _("Норматив, рядок {i}: {e}").format(i=i, e=e))


def relink_semis(res: Result | None = None) -> dict[str, int]:
    """Напівфабрикати, які 1С надіслала як ТМЦ (сировину), стають НФ у складі рецептур.

    У довіднику ТМЦ 1С коржі, креми й бісквіти лежать поруч із сировиною, а нормативи на них — окремо. Якщо ТМЦ
    прийшла раніше, ніж її норматив, рядки рецептур посилаються на неї як на сировину: без собівартості з
    рецептури, харчової цінності й алергенів НФ. Тут такі рядки чернеток і версій на погодженні (затверджені незмінні)
    переходять на рецептуру НФ, а сам запис ТМЦ м'яко видаляється, коли на нього більше ніщо не посилається.
    Безпечно запускати повторно (після кожного обміну й під час старту, `manage.py relink_semis`).
    """
    res = res or Result()
    recipes = {
        r.external_id: r
        for r in Recipe.objects.filter(scope="PRODUCTION").exclude(external_id="").only("id", "external_id", "kind",
                                                                                       "name", "piece_mass_g")
    }  # fmt: skip
    items = list(Ingredient.objects.filter(external_id__in=list(recipes)))
    # «Норматив» у 1С буває й на пакування: «Контейнер ПЕТ … пачка 1000шт» розкладається на окремі контейнери.
    # Це не напівфабрикат (у його складі немає жодного рядка з масою), тож ТМЦ лишається пакуванням у складі.
    composed = RecipeLine.objects.filter(version__recipe__in=[recipes[i.external_id] for i in items])
    with_lines = set(composed.values_list("version__recipe_id", flat=True))
    food = set(composed.filter(unit="g").exclude(type="PACK").values_list("version__recipe_id", flat=True))
    for ing in items:
        semi = recipes[ing.external_id]
        if ing.kind == "PACK" or (semi.pk in with_lines and semi.pk not in food):
            continue
        mass = semi.piece_mass_g or ing.unit_mass_g
        changed: list[RecipeLine] = []
        lines = RecipeLine.objects.filter(ingredient=ing, version__status__in=("DRAFT", "PENDING")).select_related(
            "version"
        )
        for ln in lines:
            if ln.version.recipe_id == semi.pk:
                res.error("semis", _("«{name}» містить саму себе").format(name=semi.name))
                continue
            if ln.unit == "pcs":
                if not mass:
                    # without its own composition yet (no norm from 1C, or a pack) there is nothing to fix: the line
                    # stays an item until the norm brings the mass; a remark every hour would hide real ones
                    if semi.pk in with_lines:
                        res.error("semis", _("«{name}»: невідома маса 1 шт напівфабрикату").format(name=semi.name))
                    continue
                ln.qty = (ln.qty * mass).quantize(Decimal("0.001"))
            ln.type, ln.semi, ln.ingredient, ln.unit = "SEMI", semi, None, "g"
            changed.append(ln)
        if changed:
            RecipeLine.objects.bulk_update(changed, ["type", "semi", "ingredient", "qty", "unit"])
            res.count("semis", "lines", len(changed))
            if semi.kind != "SEMI":
                semi.kind = "SEMI"
                semi.save(update_fields=["kind", "updated_at"])
        if not RecipeLine.objects.filter(ingredient=ing).exists():
            ing.soft_delete()
            res.count("semis", "items_hidden")
    return dict(res.stats.get("semis", {}))


def run_import(
    data: dict[str, Any],
    user: User | None,
    *,
    dry_run: bool = False,
    source: str = "FILE",
    filename: str = "",
    package_id: str = "",
) -> ExchangeLog:
    """Застосовує розібрані дані в одній транзакції (відкочується для перевірки) і журналює запуск."""
    res = Result(progress=live.ExchangeProgress(source, dry_run=dry_run))
    # errors are saved in the exchange log: always in the main language
    try:
        with translation.override(settings.LANGUAGE_CODE), transaction.atomic():
            products = _items(data.get("items", []), res)
            _prices(data.get("prices", []), res, user)
            _receipts(data.get("receipts", []), res, user)
            _norm_products(data.get("norm_products", []), res, user)
            _norms(data.get("norms", []), res, user)
            flagged = check_units(res.priced)
            flagged += Price.objects.filter(ingredient_id__in=res.priced, unit_check="UNIT").count()
            if flagged:
                res.count("prices", "unit_check", flagged)
            for i, (row, guid, name) in enumerate(products, 1):
                res.step("products", i, len(products))
                try:
                    _product(row, guid, name, res)
                except ValueError as e:
                    res.error("products", _("Виріб «{name}»: {e}").format(name=name, e=e))
            relink_semis(res)
            _output(data.get("output", []), res)
            look = _Lookup()
            _facts(data.get("facts", []), res, look)
            _defects(data.get("defects", []), res, look)
            _onec_costs(data.get("onec_costs", []), res, look)
            _stock(data.get("stock", []), res, look)
            _analogs(data.get("analogs", []), res, look)
            sold = _sale_prices(data.get("sale_prices", []), res)
            if sold:
                res.count("sale_prices", "main_changed", refresh_sale_prices(sold))
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    status = "DRY_RUN" if dry_run else ("PARTIAL" if res.errors else "OK")
    entry = ExchangeLog.objects.create(
        direction="IMPORT", source=source, status=status, user=user, filename=filename[:255],
        package_id=package_id[:64], stats=res.as_json(),
        errors=res.errors, finished_at=timezone.now(),
    )  # fmt: skip
    if user is not None and not dry_run:
        log(user, entry, "import", after=entry.stats)
    if res.progress is not None:
        res.progress.finish(entry.pk, status)
    if not dry_run:
        invalidate(DRAFTS_CACHE)
        invalidate(MARGIN_CACHE)
        notify_exchange(entry)
    return entry


def notify_exchange(entry: ExchangeLog) -> None:
    """Сповіщення після обміну: зауваження обміну, нові чернетки рецептур з 1С, ріст собівартості після нових цін.

    Ті самі зауваження за день сповіщаються один раз (щогодинний обмін не засипає однаковими повідомленнями).
    Тексти сповіщень зберігаються в БД — завжди основною мовою.
    """
    stats = entry.stats or {}
    if entry.errors:
        digest = hashlib.sha1("\n".join(sorted(entry.errors)).encode()).hexdigest()[:12]  # noqa: S324 - a dedup key
        total = sum(int(v.get("errors", 0)) for v in stats.values())
        # one semi-finished product used in many recipes gives the same remark per recipe: one line with a count
        counts = Counter(entry.errors)
        lines = [f"• {e}" + (f" (×{n})" if n > 1 else "") for e, n in counts.items()]
        shown = "\n".join(lines[:10])
        more = f"\n… і ще {len(lines) - 10}" if len(lines) > 10 else ""
        notify(
            MATRIX["integration"], f"exchange-errors:{timezone.localdate():%Y%m%d}:{digest}",
            f"Обмін з 1С: зауважень — {total}", shown + more, level="WARNING", link="/integration",
        )  # fmt: skip
    drafts = int(stats.get("norms", {}).get("drafts", 0))
    if drafts:
        notify(
            MATRIX["recipe.edit"], f"exchange-drafts:{entry.pk}",
            f"З 1С прийшли нові нормативи: чернеток рецептур — {drafts}",
            "Перевірте склад і затвердіть готові: «Обмін з 1С» → «Розбір чернеток».", link="/integration/drafts",
        )  # fmt: skip
    prices = stats.get("prices", {})
    if int(prices.get("created", 0)) + int(prices.get("updated", 0)):
        check_cost_rise()


def fetch() -> tuple[bytes, str]:
    """GET даних з HTTP-сервісу 1С (користувач лише на читання). Налаштування: ONEC_URL, ONEC_USER, ONEC_PASSWORD.
    Повертає тіло й мітку для журналу обміну: лише хост, ніколи не URL (він може містити токен)."""
    url = settings.ONEC_URL
    if not url:
        raise DomainError(_("Адресу HTTP-сервісу 1С не налаштовано (ONEC_URL)."))
    req = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310 - admin-set URL
    if settings.ONEC_USER:
        token = base64.b64encode(f"{settings.ONEC_USER}:{settings.ONEC_PASSWORD}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
            raw = r.read(MAX_BYTES + 1)
    except OSError as e:
        raise DomainError(_("1С недоступна: {e}").format(e=e)) from e
    host = urllib.parse.urlsplit(url).hostname or "?"
    return raw, f"HTTP-сервіс 1С ({host})"  # saved in the exchange log: main language


# ---- push from 1C ----------------------------------------------------------------------------------------------


def check_push_token(header: str) -> None:
    """Токен пакета з 1С (заголовок `Authorization: Bearer <ONEC_PUSH_TOKEN>`), порівняння за сталий час."""
    expected = settings.ONEC_PUSH_TOKEN
    if not expected:
        raise DomainError(_("Прийом пакетів з 1С вимкнено: не задано ONEC_PUSH_TOKEN."), status=503)
    scheme, _sep, token = header.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(), expected.encode()):
        raise DomainError(_("Невірний токен обміну з 1С."), status=401)


def receive_push(raw: bytes) -> tuple[ExchangeLog, bool]:
    """Пакет, який 1С надіслала сама. Повтор того самого `package_id` (1С не отримала відповідь і надіслала
    ще раз) не імпортується вдруге: повертається попередній запис журналу. Друге значення — чи це повтор."""
    data = parse(raw)
    package_id = str(data.get("package_id") or "").strip()[:64]
    base = str(data.get("base") or "").strip()[:100]
    label = f"Пакет з 1С ({base})" if base else "Пакет з 1С"  # saved in the exchange log: main language
    if data.get("dry_run") is True:  # a check from a test copy of the base: everything is rolled back
        return run_import(data, None, dry_run=True, source="PUSH", filename=label, package_id=package_id), False
    if package_id:
        done = ExchangeLog.objects.filter(package_id=package_id, source="PUSH").exclude(status="DRY_RUN").first()
        if done is not None:
            return done, True
    return run_import(data, None, source="PUSH", filename=label, package_id=package_id), False


# ---- the technologist's workbook (xlsx) ------------------------------------------------------------------------

XLSX_MAX_BYTES = 30 * 1024 * 1024
LINE_UNITS = {"kg": ("g", Decimal(1000)), "g": ("g", Decimal(1)), "l": ("g", Decimal(1000)), "pcs": ("pcs", Decimal(1))}


def parse_workbook(raw: bytes) -> workbook.Workbook:
    if len(raw) > XLSX_MAX_BYTES:
        raise DomainError(_("Файл більший за {n} МБ.").format(n=XLSX_MAX_BYTES // 1024 // 1024))
    try:
        return workbook.parse(raw)
    except Exception as e:
        raise DomainError(_("Не вдалося прочитати xlsx або xls: {e}").format(e=e)) from e


class _WorkbookImport:
    """Блоки файлу → рецептури (чернетки версій), назви складових → сировина без GUID + синоніми."""

    def __init__(self, wb: workbook.Workbook, res: Result, user: User | None, *, compare: bool = False) -> None:
        self.wb, self.res, self.user = wb, res, user
        self.diffs: list[dict[str, Any]] | None = [] if compare else None  # compare mode: nothing is kept
        self.same = 0
        self.ingredients: dict[tuple[str, str], Ingredient] = {}
        self.recipes: dict[int, Recipe] = {}  # id(block) -> recipe
        self.stubs: dict[str, Recipe] = {}
        self.onec: dict[str, dict[str, Ingredient]] = {}  # kind -> canonical name -> 1C item
        # semi-product index by normalized title (whole title and its first part), production and lab apart
        self.index: dict[bool, dict[str, workbook.Block]] = {False: {}, True: {}}
        semi_names = {matching.normalize(ln.name) for b in wb.blocks for ln in b.lines if ln.type in ("SEMI", "ANY")}
        self.semi_blocks: set[int] = set()
        # the same title can repeat on a sheet (variants side by side): number them so re-import is stable
        self.names: dict[int, str] = {}
        seen: Counter[tuple[str, str]] = Counter()
        for b in wb.blocks:
            seen[(b.sheet, b.title)] += 1
            n = seen[(b.sheet, b.title)]
            self.names[id(b)] = b.title[:250] if n == 1 else f"{b.title[:240]} ({n})"
        for b in wb.blocks:
            for key in self._title_keys(b):
                self.index[b.lab].setdefault(key, b)
                if key in semi_names:
                    self.semi_blocks.add(id(b))

    @staticmethod
    def _title_keys(b: workbook.Block) -> list[str]:
        first = b.title.split(" — ")[0]
        keys = []
        for t in (b.title, first):
            typ, name = workbook.split_type(t)
            keys.append(matching.normalize(name if typ != "ANY" else t))
        return list(dict.fromkeys(k for k in keys if k))

    def _find_block(self, name: str, lab: bool) -> workbook.Block | None:
        key = matching.normalize(name)
        return (self.index[True].get(key) if lab else None) or self.index[False].get(key)

    def _ingredient(self, name: str, kind: str, unit: str) -> Ingredient:
        key = (matching.normalize(name), kind)
        if key in self.ingredients:
            return self.ingredients[key]
        alias = IngredientAlias.objects.select_related("ingredient").filter(alias_key=key[0]).first()
        ing = alias.ingredient if alias and alias.ingredient.deleted_at is None else None
        if ing is None:
            ing = Ingredient.objects.filter(name__iexact=name, kind=kind).first()
        if ing is None:  # the same name in other words: «Мука пшеничная в/с» = «Борошно пшеничне вищого гатунку»
            ing = self._onec(kind).get(matching.canonical(name))
            if ing is not None:
                self.res.count("ingredients", "found_1c")
        if ing is None:
            ing = Ingredient.objects.create(
                name=name[:255], kind=kind, unit="pcs" if unit == "pcs" else "kg", needs_review=True,
                note="Створено з файлу технолога: зіставте з 1С.",  # stored: main language
            )  # fmt: skip
            self.res.count("ingredients", "created")
        else:
            self.res.count("ingredients", "found")
        matching.remember_alias(ing, name, "XLSX", confirmed=False)
        self.ingredients[key] = ing
        return ing

    def _onec(self, kind: str) -> dict[str, Ingredient]:
        if kind not in self.onec:
            items = Ingredient.objects.filter(kind=kind).exclude(external_id="").only("id", "name", "kind", "unit")
            index: dict[str, Ingredient] = {}
            for ing in items:
                index.setdefault(matching.canonical(ing.name), ing)
            self.onec[kind] = index
        return self.onec[kind]

    def _stub(self, name: str) -> Recipe:
        key = matching.normalize(name)
        if key not in self.stubs:
            rec = matching.find_recipe(name)
            if rec is not None:
                matching.remember_recipe_alias(rec, name, "XLSX", confirmed=False)
                self.res.count("recipes", "found_1c")
            else:
                rec = Recipe.objects.filter(name__iexact=name, kind="SEMI", scope="PRODUCTION").first()
            if rec is None:
                rec = Recipe.objects.create(
                    kind="SEMI", name=name[:255], origin="xlsx: немає рецептури у файлі", created_by=self.user
                )
                self.res.count("recipes", "stubs")
            self.stubs[key] = rec
        return self.stubs[key]

    def _recipe(self, b: workbook.Block) -> Recipe:
        if id(b) in self.recipes:
            return self.recipes[id(b)]
        kind = b.kind or ("SEMI" if id(b) in self.semi_blocks else "PRODUCT")
        scope = "LAB" if b.lab else "PRODUCTION"
        origin = f"xlsx: {b.sheet}"[:255]
        name = self.names[id(b)]
        rec = None if b.lab else self._from_1c(b)
        if rec is None:
            rec = Recipe.objects.filter(name=name, origin=origin, scope=scope).first()
        if rec is None and b.kind == "SEMI":  # sign-off cards repeat one semi-product across files: one recipe
            rec = Recipe.objects.filter(name=name, kind="SEMI", scope=scope, origin__startswith="xlsx:").first()
        if rec is None:
            rec = Recipe.objects.create(
                kind=kind, scope=scope, status="DEVELOPMENT" if b.lab else "ACTIVE", name=name, origin=origin,
                created_by=self.user,
            )  # fmt: skip
            self.res.count("recipes", "created")
        self._sku(rec, b)
        self.recipes[id(b)] = rec
        return rec

    @staticmethod
    def _sku(rec: Recipe, b: workbook.Block) -> None:
        """Штрихкод і мережа з калькуляції «на підпис» — лише в порожні поля (1С і технолог мають перевагу)."""
        changed = []
        if b.ean and not rec.ean:
            rec.ean = b.ean
            changed.append("ean")
        if b.label and not rec.variant_label:
            rec.variant_label = b.label[:64]
            changed.append("variant_label")
        if changed:
            rec.save(update_fields=[*changed, "updated_at"])

    def _from_1c(self, b: workbook.Block) -> Recipe | None:
        """Рецептура з 1С для блоку файлу (за синонімом або тією самою назвою): склад дає 1С, тож блок лише
        додає синонім, а посилання інших блоків на цей НФ ведуть на рецептуру з 1С."""
        for title in (b.title, b.title.split(" — ")[0]):
            typ, name = workbook.split_type(title)
            rec = matching.find_recipe(name if typ != "ANY" else title)
            if rec is not None:
                matching.remember_recipe_alias(rec, title, "XLSX", confirmed=False)
                return rec
        return None

    def _line(self, b: workbook.Block, ln: workbook.Line) -> dict[str, Any] | None:
        unit, factor = LINE_UNITS[ln.unit]
        qty = (ln.qty * factor).quantize(Decimal("0.001"))
        if qty <= 0:
            return None
        typ = ln.type
        target = ln.ref or (self._find_block(ln.name, b.lab) if typ in ("SEMI", "ANY") else None)
        if typ == "ANY":
            typ = "SEMI" if target is not None else "RAW"
        if typ == "SEMI":
            if target is b:
                self.res.error("recipes", f"{b.sheet}!{ln.row}: «{ln.name}» посилається на власний блок")
                return None
            semi = self._recipe(target) if target is not None else self._stub(ln.name)
            if semi.kind != "SEMI":
                semi.kind = "SEMI"
                semi.save(update_fields=["kind", "updated_at"])
            return {"type": "SEMI", "semi": semi, "qty": qty, "unit": unit}
        return {"type": typ, "ingredient": self._ingredient(ln.name, typ, ln.unit), "qty": qty, "unit": unit}

    def run(self) -> None:
        total = len(self.wb.blocks)
        for i, b in enumerate(self.wb.blocks, 1):
            self.res.step("recipes", i, total)
            rec = self._recipe(b)
            if rec.external_id and self.diffs is None:  # 1C is the source of norms: the title becomes an alias
                self.res.count("recipes", "from_1c")
                continue
            lines = [x for x in (self._line(b, ln) for ln in b.lines) if x is not None]
            if not lines:
                continue
            yield_g = self._yield(b, lines)
            if self.diffs is not None:
                self._compare(b, rec, yield_g, lines)
                continue
            if b.per_piece and yield_g > 0 and rec.piece_mass_g is None:
                rec.piece_mass_g, rec.pcs_per_batch = yield_g.quantize(Decimal("0.001")), Decimal(1)
                rec.save(update_fields=["piece_mass_g", "pcs_per_batch", "updated_at"])
            # stored: always in the main language
            comment = f"Імпорт з файлу технолога: «{b.sheet}», рядок {b.row}. Перевірте вихід і норми."
            draft = save_draft(rec, yield_g, lines, comment, self.user)
            self.res.count("recipes", "drafts" if draft else "unchanged")

    @staticmethod
    def _yield(b: workbook.Block, lines: list[dict[str, Any]]) -> Decimal:
        mass = b.piece_mass_g()
        if b.yield_g is not None:  # «Вихід» of a semi-product from a sign-off card
            yield_g = b.yield_g
        elif mass is not None:
            yield_g = mass
        elif b.per_piece:
            yield_g = sum((x["qty"] for x in lines if x["unit"] == "g" and x["type"] != "PACK"), Decimal(0))
        else:
            yield_g = Decimal(1000)
        return (yield_g or Decimal(1000)).quantize(Decimal("0.001"))

    def _compare(self, b: workbook.Block, rec: Recipe, yield_g: Decimal, lines: list[dict[str, Any]]) -> None:
        """Склад блоку файлу проти чинної версії рецептури (затвердженої, інакше останньої)."""
        assert self.diffs is not None
        base = rec.current_version()
        after: list[compare.Item] = []
        for ln in lines:
            item: Recipe | Ingredient = ln["semi"] if ln["type"] == "SEMI" else ln["ingredient"]
            new_key: compare.Key = ("SEMI" if ln["type"] == "SEMI" else "ING", item.pk)
            after.append(compare.Item(new_key, ln["type"], item.name, ln["qty"], ln["unit"]))
        before: list[compare.Item] = []
        for x in base.lines.select_related("semi", "ingredient") if base is not None else []:
            name = x.semi.name if x.semi is not None else x.ingredient.name if x.ingredient is not None else "—"
            old_key: compare.Key = ("SEMI", x.semi_id) if x.semi_id else ("ING", x.ingredient_id)
            before.append(compare.Item(old_key, x.type, name, x.qty, x.unit))
        rows = compare.diff_items(before, after)
        if base is not None and not rows and base.yield_g == yield_g:
            self.same += 1
            return
        self.diffs.append(
            {
                "recipe_id": rec.pk if base is not None else None,
                "name": rec.name,
                "kind": rec.kind,
                "from_1c": bool(rec.external_id),
                "status": "new" if base is None else "changed",
                "version": f"v{base.no} ({base.get_status_display()})" if base is not None else "",
                "sheet": b.sheet,
                "row": b.row,
                "yield_before": base.yield_g if base is not None else None,
                "yield_after": yield_g,
                "lines": rows,
            }
        )


def import_workbook(raw: bytes, user: User | None, *, dry_run: bool = False, filename: str = "") -> ExchangeLog:
    """Імпорт робочого файлу технолога або калькуляцій «на підпис» (xlsx, xls): рецептури — чернетками версій,
    складові — сировиною без GUID 1С з позначкою «перевірити» (далі — зіставлення з 1С). Ціни з файлу не беруться,
    але розбіжності цін у файлі потрапляють у зауваження журналу."""
    wb = parse_workbook(raw)
    res = Result(progress=live.ExchangeProgress("XLSX", dry_run=dry_run))
    for w in wb.warnings:
        res.error("recipes", w)
    try:
        with translation.override(settings.LANGUAGE_CODE), transaction.atomic():
            _WorkbookImport(wb, res, user).run()
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    res.count("recipes", "blocks", len(wb.blocks))
    status = "DRY_RUN" if dry_run else ("PARTIAL" if res.errors else "OK")
    entry = ExchangeLog.objects.create(
        direction="IMPORT", source="XLSX", status=status, user=user, filename=filename[:255],
        stats=res.as_json(), errors=res.errors, finished_at=timezone.now(),
    )  # fmt: skip
    if user is not None and not dry_run:
        log(user, entry, "import", after=entry.stats)
    if not dry_run:
        invalidate(DRAFTS_CACHE)
        invalidate(MARGIN_CACHE)
    if res.progress is not None:
        res.progress.finish(entry.pk, status)
    return entry


def compare_workbook(raw: bytes, user: User | None) -> dict[str, Any]:
    """Що у файлі технолога інакше, ніж у програмі: для кожної калькуляції — нова рецептура або зміни складу
    й виходу проти чинної версії (затвердженої, інакше останньої), зокрема рецептур з 1С. Нічого не зберігається:
    розбір іде тим самим шляхом, що й імпорт, у транзакції, яку скасовано."""
    wb = parse_workbook(raw)
    res = Result()
    job = _WorkbookImport(wb, res, user, compare=True)
    try:
        with translation.override(settings.LANGUAGE_CODE), transaction.atomic():
            job.run()
            raise _DryRun
    except _DryRun:
        pass
    diffs = job.diffs or []
    return {
        "blocks": len(wb.blocks),
        "same": job.same,
        "changed": sum(1 for d in diffs if d["status"] == "changed"),
        "new": sum(1 for d in diffs if d["status"] == "new"),
        "recipes": diffs,
        "warnings": wb.warnings,
    }


# ---- dry matter, fat and sugar from the technologist's workbook -------------------------------------------------


@dataclass
class SolidsRow:
    name: str
    target_id: int | None
    target: str
    score: float
    dry: Decimal | None
    fat: Decimal | None
    sugar: Decimal | None
    filled: list[str]
    note: str


@dataclass
class SolidsResult:
    names: int = 0
    matched: int = 0
    updated: int = 0
    rows: list[SolidsRow] = field(default_factory=list)


SOLIDS_FIELDS = (("dry", "dry_matter_pct"), ("fat", "fat"), ("sugar", "sugar_pct"))


def _agreed(values: list[Decimal | None]) -> tuple[Decimal | None, bool]:
    """Значення, якщо всі згадки у файлі однакові; (None, True) — у файлі різні значення (конфлікт)."""
    known = {v.normalize() for v in values if v is not None}
    if len(known) > 1:
        return None, True
    return (next(iter(known)) if known else None), False


def _solids_target(name: str, pool: matching.Pool[Ingredient], index: dict[str, Ingredient]) -> tuple[
    Ingredient | None, float
]:  # fmt: skip
    ing = matching.find_by_alias(name)
    if ing is None:
        alias = IngredientAlias.objects.select_related("ingredient").filter(alias_key=matching.normalize(name)).first()
        ing = alias.ingredient if alias is not None and alias.ingredient.deleted_at is None else None
    if ing is None:
        ing = index.get(matching.canonical(name))
    if ing is not None:
        return (ing, 1.0) if ing.kind == "RAW" else (None, 0.0)
    found = pool.candidates(name, limit=2)
    if not found:
        return None, 0.0
    best = found[0]
    sure = best.score >= matching.SURE_SCORE and (len(found) == 1 or best.score - found[1].score >= 0.05)
    return (best.ingredient if sure else None), best.score


def import_solids(raw: bytes, user: User | None, *, dry_run: bool = False) -> SolidsResult:
    """СР, жир і цукор сировини з розрахункових листів файлу технолога → порожні поля карток сировини.

    Назва з файлу шукається так само, як під час імпорту рецептур (синонім, точна назва, та сама назва іншими
    словами), далі — найсхожіша сировина з 1С, лише якщо збіг майже точний і однозначний. Заповнюються лише
    порожні поля; якщо у файлі для назви різні значення (у різних листах), поле пропускається. `dry_run` —
    лише показує, що буде заповнено.
    """
    if len(raw) > XLSX_MAX_BYTES:
        raise DomainError(_("Файл більший за {n} МБ.").format(n=XLSX_MAX_BYTES // 1024 // 1024))
    try:
        found = workbook.parse_solids(raw)
    except Exception as e:
        raise DomainError(_("Не вдалося прочитати xlsx: {e}").format(e=e)) from e
    groups: dict[str, list[workbook.Solids]] = {}
    for s in found:
        groups.setdefault(matching.normalize(s.name), []).append(s)
    raw_items = list(Ingredient.objects.filter(kind="RAW").exclude(external_id=""))
    pool = matching.Pool(raw_items)
    index: dict[str, Ingredient] = {}
    for ing in raw_items:
        index.setdefault(matching.canonical(ing.name), ing)
    res = SolidsResult(names=len(groups))
    try:
        with transaction.atomic():
            for items in groups.values():
                res.rows.append(_apply_solids(items, pool, index, user, res))
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    res.rows.sort(key=lambda r: (r.target_id is None, r.name.lower()))
    return res


def _apply_solids(
    items: list[workbook.Solids], pool: matching.Pool[Ingredient], index: dict[str, Ingredient], user: User | None,
    res: SolidsResult,
) -> SolidsRow:  # fmt: skip
    name = items[0].name
    values: dict[str, Decimal | None] = {}
    conflicts = []
    for key, _f in SOLIDS_FIELDS:
        v, conflict = _agreed([getattr(s, key) for s in items])
        values[key] = v
        if conflict:
            conflicts.append(key)
    ing, score = _solids_target(name, pool, index)
    row = SolidsRow(name, None, "", score, values["dry"], values["fat"], values["sugar"], [], "")
    notes = []
    if conflicts:
        sheets = ", ".join(sorted({s.sheet for s in items}))
        notes.append(_("у файлі різні значення ({fields}; листи: {sheets})").format(
            fields=", ".join(conflicts), sheets=sheets))  # fmt: skip
    if ing is None:
        notes.append(_("немає однозначної сировини з 1С — додайте синонім на екрані «Зіставлення з 1С»"))
        row.note = "; ".join(notes)
        return row
    res.matched += 1
    row.target_id, row.target = ing.pk, ing.name
    changed = {f: values[key] for key, f in SOLIDS_FIELDS if values[key] is not None and getattr(ing, f) is None}
    sugar = changed.get("sugar_pct")
    if sugar is not None:
        dry = changed.get("dry_matter_pct", ing.dry_matter_pct)
        if dry is not None and sugar > dry:
            del changed["sugar_pct"]
            notes.append(_("цукор більший за СР — пропущено"))
    if changed:
        for f, v in changed.items():
            setattr(ing, f, v)
        ing.save(update_fields=[*changed, "updated_at"])
        log(user, ing, "update", after={f: str(v) for f, v in changed.items()} | {"source": "xlsx"})
        res.updated += 1
        row.filled = list(changed)
    elif not notes:
        notes.append(_("поля вже заповнені"))
    row.note = "; ".join(notes)
    return row
