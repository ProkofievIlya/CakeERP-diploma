"""Масове заповнення харчової цінності, сухих речовин і складу сировини через xlsx-шаблон.

З 1С приходять лише назва, одиниця, ціна й штрихкод сировини; харчову цінність, СР, цукор, склад-компоненти
й алергени технолог вносить сам. Шаблон вивантажує сировину (за бажанням — лише незаповнену) з поточними
значеннями; технолог заповнює його в Excel і завантажує назад. Записи шукаються за колонкою ID; порожня клітинка
значення не змінює; рядок з помилкою пропускається цілком, решта зберігається (пункт ТЗ 5).
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import translation
from django.utils.translation import gettext as _

from apps.core.audit import log
from apps.core.exceptions import DomainError
from apps.core.typing import Actor

from .domain import ALLERGENS
from .models import Ingredient

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20000
HUNDRED = Decimal(100)
NONE_WORDS = {"-", "—", "немає", "нема", "ні", "none", "no"}


@dataclass(frozen=True)
class Column:
    field: str  # Ingredient field; "" for read-only columns
    title: str  # header in the file: always in the main language (the file is filled in by the technologist)
    width: int
    kind: str = "text"  # text | number | allergens | readonly
    places: int = 3


COLUMNS = [
    Column("id", "ID", 8, "readonly"),
    Column("code_1c", "Код 1С", 12, "readonly"),
    Column("name", "Найменування", 40, "readonly"),
    Column("group_1c", "Група 1С", 20, "readonly"),
    Column("unit", "Од.", 6, "readonly"),
    Column("protein", "Білки, г/100 г", 10, "number"),
    Column("fat", "Жири, г/100 г", 10, "number"),
    Column("sat_fat", "у т. ч. насичені, г/100 г", 12, "number"),
    Column("carbs", "Вуглеводи, г/100 г", 12, "number"),
    Column("fiber", "Клітковина, г/100 г", 12, "number"),
    Column("dry_matter_pct", "Сухі речовини, %", 12, "number", 4),
    Column("sugar_pct", "Цукор, %", 10, "number", 4),
    Column("salt", "Сіль, г/100 г", 10, "number"),
    Column("label_name", "Назва для етикетки", 30),
    Column("composition", "Склад (компоненти)", 50),
    Column("allergens", "Алергени", 30, "allergens"),
]
EDITABLE = [c for c in COLUMNS if c.kind != "readonly"]


def _allergen_map() -> dict[str, str]:
    """Назва алергену (українською чи англійською) або код → код."""
    out = {k.casefold(): k for k in ALLERGENS}
    for lang in ("uk", "en"):
        with translation.override(lang):
            out |= {str(v).casefold(): k for k, v in ALLERGENS.items()}
    return out


def missing_q() -> Q:
    """Сировина, у якої не заповнено харчову цінність, насичені жири, сіль або сухі речовини."""
    return Q(protein__isnull=True) | Q(fat__isnull=True) | Q(carbs__isnull=True) | Q(dry_matter_pct__isnull=True)


def _allergen_names(codes: list[str]) -> str:
    return ", ".join(str(ALLERGENS[c]) for c in codes if c in ALLERGENS)


USAGE_TITLE = "У рецептурах"
HINT_TITLE = "Підказка (перевірте!)"


def usage() -> dict[int, int]:
    """Сировина в чинних версіях і чернетках живих рецептур: id → у скількох рецептурах."""
    from django.db.models import Count

    from apps.recipes.models import RecipeLine

    rows = (
        RecipeLine.objects.filter(ingredient__isnull=False, type="RAW", version__recipe__deleted_at__isnull=True)
        .exclude(version__status="SUPERSEDED")
        .values("ingredient_id")
        .annotate(n=Count("version__recipe", distinct=True))
    )
    return {r["ingredient_id"]: r["n"] for r in rows}


def stats() -> dict[str, int]:
    """Скільки сировини без харчової цінності і СР — усього й серед тієї, що справді є в рецептурах (пункт ТЗ 5)."""
    from . import typical

    used = usage()
    raw = Ingredient.objects.filter(kind="RAW")
    in_use = raw.filter(pk__in=list(used))
    no_kbzhv = Q(protein__isnull=True) | Q(fat__isnull=True) | Q(carbs__isnull=True)
    missing = list(in_use.filter(no_kbzhv | Q(dry_matter_pct__isnull=True)).values_list("name", flat=True))
    return {
        "raw_total": raw.count(),
        "used": in_use.count(),
        "used_missing_kbzhv": in_use.filter(no_kbzhv).count(),
        "used_missing_dry": in_use.filter(dry_matter_pct__isnull=True).count(),
        "used_missing_declaration": in_use.filter(Q(sat_fat__isnull=True) | Q(salt__isnull=True)).count(),
        "used_missing_with_typical": sum(1 for n in missing if typical.suggest(n) is not None),
        "unused_missing": raw.exclude(pk__in=list(used)).filter(no_kbzhv).count(),
    }


def export(qs: QuerySet[Ingredient], *, used: dict[int, int] | None = None, suggest: bool = False) -> bytes:
    """Шаблон xlsx: лист «Сировина» з поточними значеннями й лист «Як заповнити» (завжди основною мовою).

    `used` — лише сировина з рецептур (id → у скількох рецептурах), спершу найуживаніша; `suggest` — порожні
    клітинки заповнюються типовими значеннями з довідника (typical.py), підсвіченими жовтим для перевірки.
    """
    with translation.override(settings.LANGUAGE_CODE):
        return _export(qs, used, suggest)


def _export(qs: QuerySet[Ingredient], used: dict[int, int] | None, suggest: bool) -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    from . import typical

    wb = openpyxl.Workbook()
    wb.remove(wb.worksheets[0])
    ws = wb.create_sheet("Сировина")
    extra = ([USAGE_TITLE] if used is not None else []) + ([HINT_TITLE] if suggest else [])
    ws.append([c.title for c in COLUMNS] + extra)
    grey = PatternFill("solid", fgColor="EEEEEE")
    yellow = PatternFill("solid", fgColor="FFF2B3")
    for i in range(1, len(COLUMNS) + len(extra) + 1):
        ws.cell(row=1, column=i).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(i)].width = COLUMNS[i - 1].width if i <= len(COLUMNS) else 30
    items = list(qs.filter(pk__in=list(used)) if used is not None else qs)
    items.sort(key=lambda x: (-(used or {}).get(x.pk, 0), x.name.lower()))
    for ing in items[:MAX_ROWS]:
        hint = typical.suggest(ing.name) if suggest else None
        filled: set[int] = set()
        row: list[Any] = []
        for i, c in enumerate(COLUMNS, 1):
            v = getattr(ing, c.field)
            if v is None and hint is not None and c.field in typical.FIELDS:
                v = getattr(hint, c.field)
                filled.add(i)
            if c.kind == "allergens":
                v = _allergen_names(v or [])
            elif isinstance(v, Decimal):
                v = float(v.normalize())  # a number cell in Excel; read back as Decimal(str(...))
            row.append("" if v is None else v)
        if used is not None:
            row.append(used.get(ing.pk, 0))
        if suggest:
            row.append(f"типові значення: {hint.title}" if hint is not None and filled else "")
        ws.append(row)
        for i, c in enumerate(COLUMNS, 1):
            if c.kind == "readonly":
                ws.cell(row=ws.max_row, column=i).fill = grey
            elif i in filled:
                ws.cell(row=ws.max_row, column=i).fill = yellow
    ws.freeze_panes = "F2"
    help_ws = wb.create_sheet("Як заповнити")
    for line in [
        "Заповніть білі колонки й завантажте файл у розділі «Сировина і пакування» → «Харчова цінність через Excel».",
        "Сірі колонки (ID, код, найменування) не змінюйте: за ID програма знаходить запис.",
        "Порожня клітинка — значення не змінюється. Числа — на 100 г продукту, десятковий роздільник кома або крапка.",
        "Білки + жири + вуглеводи + клітковина — не більше 100 г; цукор — не більше сухих речовин;",
        "насичені жири — не більше жирів.",
        "Насичені жири й сіль потрібні для декларації поживної цінності на етикетці (закон 2639-VIII).",
        "Алергени — через кому назвами зі списку нижче; «немає» — алергенів немає.",
        "Жовті клітинки — типові значення з довідника програми (колонка «Підказка»): звірте їх зі специфікацією",
        "постачальника, виправте або очистьте; після завантаження вони збережуться як ваші.",
        "",
        "Алергени:",
        *[f"• {v}" for v in ALLERGENS.values()],
    ]:
        help_ws.append([str(line)])
    help_ws.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@dataclass
class ImportResult:
    rows: int = 0
    updated: int = 0
    unchanged: int = 0
    issues: list[str] = field(default_factory=list)


def _number(v: Any, c: Column) -> Decimal:
    try:
        d = Decimal(str(v).strip().replace(",", ".").replace("\xa0", "").replace(" ", ""))
    except InvalidOperation as e:
        raise ValueError(_("«{col}»: не число «{v}»").format(col=c.title, v=v)) from e
    if not d.is_finite() or d < 0 or d > HUNDRED:
        raise ValueError(_("«{col}»: має бути від 0 до 100").format(col=c.title))
    return d.quantize(Decimal(1).scaleb(-c.places))


def _allergens(v: str) -> list[str]:
    if v.strip().casefold() in NONE_WORDS:
        return []
    names = _allergen_map()
    codes: list[str] = []
    for part in (p.strip() for p in v.replace(";", ",").split(",")):
        if not part:
            continue
        code = names.get(part.casefold())
        if code is None:
            raise ValueError(_("невідомий алерген «{name}»").format(name=part))
        if code not in codes:
            codes.append(code)
    return codes


def _parse_row(cells: dict[str, Any]) -> dict[str, Any]:
    """Значення заповнених клітинок рядка (порожні пропускаються); ValueError — помилка рядка."""
    out: dict[str, Any] = {}
    for c in EDITABLE:
        v = cells.get(c.field)
        if v is None or str(v).strip() == "":
            continue
        if c.kind == "number":
            out[c.field] = _number(v, c)
        elif c.kind == "allergens":
            out[c.field] = _allergens(str(v))
        else:
            text = str(v).strip()
            out[c.field] = text[:255] if c.field == "label_name" else text
    return out


def _check(ing: Ingredient, values: dict[str, Any]) -> None:
    merged = {f: values.get(f, getattr(ing, f)) for f in ("protein", "fat", "carbs", "fiber", "dry_matter_pct")}
    total = sum((merged[f] or Decimal(0) for f in ("protein", "fat", "carbs", "fiber")), Decimal(0))
    if total > HUNDRED:
        raise ValueError(_("білки + жири + вуглеводи + клітковина = {total} г, більше 100 г").format(total=total))
    fat, sat = values.get("fat", ing.fat), values.get("sat_fat", ing.sat_fat)
    if fat is not None and sat is not None and sat > fat:
        raise ValueError(_("насичених жирів ({sat} г) більше, ніж жирів ({fat} г)").format(sat=sat, fat=fat))
    sugar = values.get("sugar_pct", ing.sugar_pct)
    dry = merged["dry_matter_pct"]
    if sugar is not None and dry is not None and sugar > dry:
        raise ValueError(_("цукор ({sugar} %) більший за сухі речовини ({dry} %)").format(sugar=sugar, dry=dry))


def _read(raw: bytes) -> list[tuple[int, dict[str, Any]]]:
    import openpyxl

    if len(raw) > MAX_BYTES:
        raise DomainError(_("Файл завеликий."), "file")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as e:
        raise DomainError(_("Не вдалося прочитати xlsx: {e}").format(e=e), "file") from e
    try:
        rows = wb.worksheets[0].iter_rows(values_only=True, max_row=MAX_ROWS + 1)
        header = [str(v or "").strip() for v in next(rows, ())]
        by_title = {c.title.casefold(): c.field for c in COLUMNS}
        fields = [by_title.get(h.casefold(), "") for h in header]
        if "id" not in fields:
            raise DomainError(_("У першому рядку немає колонки «ID»: завантажте шаблон із програми."), "file")
        return [
            (n, {f: v for f, v in zip(fields, row, strict=False) if f})
            for n, row in enumerate(rows, 2)
            if any(v not in (None, "") for v in row)
        ]
    finally:
        wb.close()


class _DryRun(Exception):
    pass


def import_(raw: bytes, user: Actor, *, dry_run: bool = False) -> ImportResult:
    """Застосовує заповнений шаблон: змінює лише заповнені клітинки, кожна зміна — у журнал аудиту.

    `dry_run` перевіряє файл і нічого не зберігає.
    """
    rows = _read(raw)
    res = ImportResult(rows=len(rows))
    ids = {int(c["id"]) for _n, c in rows if str(c.get("id") or "").strip().isdigit()}
    try:
        with transaction.atomic():
            found = Ingredient.objects.select_for_update().in_bulk(list(ids))
            for n, cells in rows:
                try:
                    _apply_row(n, cells, found, user, res)
                except ValueError as e:
                    res.issues.append(_("Рядок {n}: {e}").format(n=n, e=e))
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return res


def _apply_row(n: int, cells: dict[str, Any], found: dict[int, Ingredient], user: Actor, res: ImportResult) -> None:
    raw_id = str(cells.get("id") or "").strip()
    ing = found.get(int(raw_id)) if raw_id.isdigit() else None
    if ing is None:
        raise ValueError(_("сировину з ID «{id}» не знайдено").format(id=raw_id))
    values = _parse_row(cells)
    _check(ing, values)
    changed = {f: v for f, v in values.items() if getattr(ing, f) != v}
    if "allergens" in values and not ing.allergens_verified:
        changed.setdefault("allergens", values["allergens"])
    if not changed:
        res.unchanged += 1
        return
    before = {f: _plain(getattr(ing, f)) for f in changed}
    for f, v in changed.items():
        setattr(ing, f, v)
    update = [*changed, "updated_at"]
    if "allergens" in changed:
        ing.allergens_verified = True  # the technologist set them explicitly
        update.append("allergens_verified")
    ing.save(update_fields=update)
    log(user, ing, "update", before=before, after={f: _plain(v) for f, v in changed.items()})
    res.updated += 1


def _plain(v: Any) -> Any:
    return str(v) if isinstance(v, Decimal) else v
