"""Проробки: створення сценарію з рецептури, порівняння «було / стало», акти списання на проробку.

Розрахунки — лише calc.py (calc_recipe, expand_to_ingredients); тут — дані й правила документа.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.catalog.models import Ingredient
from apps.catalog.selectors import supplier_comparison, supplier_prices
from apps.core.audit import log
from apps.core.documents import lock_draft, mark_posted
from apps.core.exceptions import DomainError
from apps.core.models import User
from apps.recipes.calc import (
    IngredientData,
    LineInput,
    RecipeCalc,
    RecipeInput,
    calc_recipe,
    change_pct,
    diameter_factor,
    expand_to_ingredients,
    margin,
    median,
    price_for_margin,
    pricing,
    purchase_qty,
    q,
    resize_qty,
    solids_summary,
    to_basis,
)
from apps.recipes.models import Recipe
from apps.recipes.selectors import DbResolver
from apps.recipes.services import check_lines

from .models import Scenario, ScenarioLine, ScenarioSupplier, WriteOff, WriteOffLine


class ScenarioResolver(DbResolver):
    """Резолвер з цінами сценарію поверх цін з 1С (ціна задається за одиницю закупівлі)."""

    def __init__(self, prices: dict[int, Decimal], **kw: Any) -> None:
        super().__init__(**kw)
        self.prices = prices

    def ingredient(self, id: int) -> IngredientData | None:
        data = super().ingredient(id)
        if data is not None and id in self.prices:
            return dataclasses.replace(data, price=self.prices[id])
        return data


def scenario_input(s: Scenario) -> RecipeInput:
    return RecipeInput(
        id=s.recipe_id,
        name=s.name,
        yield_g=s.yield_g,
        lines=[
            LineInput(
                type=ln.type,
                qty=ln.qty,
                ingredient_id=ln.ingredient_id,
                semi_id=ln.semi_id,
                unit=ln.unit,
                waste_pct=ln.waste_pct,
            )
            for ln in s.lines.all()
        ],
        may_contain=list(s.recipe.may_contain or []),
    )


def scenario_prices(s: Scenario) -> dict[int, Decimal]:
    """Ціни сценарію: спершу ціни обраних постачальників (у всьому дереві), поверх — ціна, задана в рядку."""
    prices = {x.ingredient_id: x.price for x in s.suppliers.all()}
    prices.update({ln.ingredient_id: ln.price for ln in s.lines.all() if ln.ingredient_id and ln.price is not None})
    return prices


def scenario_calc(s: Scenario) -> tuple[RecipeCalc, ScenarioResolver]:
    prices = scenario_prices(s)
    r = ScenarioResolver(prices, include_lab=True, overrides={s.recipe_id: scenario_input(s)})
    return calc_recipe(s.recipe_id, r), r


@dataclasses.dataclass(frozen=True)
class Resize:
    """Перерахунок торта під інший діаметр (і, за бажанням, висоту), см."""

    d_from: Decimal
    d_to: Decimal
    h_from: Decimal | None = None
    h_to: Decimal | None = None

    @property
    def k(self) -> Decimal:
        return diameter_factor(self.d_from, self.d_to, self.h_from, self.h_to)

    def title(self) -> str:
        """Підпис для назви проробки: «Ø 18 → 16 см» (і висота, якщо задана). Зберігається в БД — не перекладається."""
        text = f"Ø {_cm(self.d_from)} → {_cm(self.d_to)} см"
        if self.h_from is not None and self.h_to is not None:
            text += f", висота {_cm(self.h_from)} → {_cm(self.h_to)} см"
        return text


def _cm(x: Decimal) -> str:
    return format(x.normalize(), "f").replace(".", ",")


@transaction.atomic
def create_scenario(
    recipe: Recipe,
    user: User,
    name: str = "",
    resize: Resize | None = None,
    supplier: tuple[Ingredient, str] | None = None,
) -> Scenario:
    """Новий сценарій: склад і вихід чинної версії рецептури (або порожній, якщо версій немає).

    З `resize` склад перераховується під інший діаметр торта: сировина, НФ і вихід множаться на
    `k = (D₂ / D₁)² × (H₂ / H₁)`, пакування лишається як було (docs/calc-rules.md §15).
    """
    v = recipe.current_version()
    k = resize.k if resize else Decimal(1)
    # stored in the database: not translated
    if resize:
        default = f"{recipe.name} — {resize.title()}"
    elif supplier:
        default = f"{recipe.name} — {supplier[0].name} від «{supplier[1]}»"
    else:
        default = f"{recipe.name} — проробка"
    s = Scenario.objects.create(
        recipe=recipe, name=(name or default)[:255], yield_g=(v.yield_g if v else Decimal(1000)) * k,
        comment=f"Коефіцієнт перерахунку k = {q(k, 4)}" if resize else "", created_by=user,
    )  # fmt: skip
    if v is not None:
        ScenarioLine.objects.bulk_create(
            ScenarioLine(
                scenario=s, pos=ln.pos, type=ln.type, ingredient_id=ln.ingredient_id, semi_id=ln.semi_id,
                qty=resize_qty(ln.type, ln.qty, k), unit=ln.unit, waste_pct=ln.waste_pct,
            )
            for ln in v.lines.all()
        )  # fmt: skip
    after: dict[str, Any] = {"recipe": recipe.pk, "version": v.no if v else None}
    if resize:
        after["resize"] = {"title": resize.title(), "k": q(k, 4)}
    log(user, s, "create", after=after)
    if supplier:
        set_supplier(s, supplier[0], supplier[1], user)
    return s


def supplier_options(s: Scenario) -> list[dict[str, Any]]:
    """Сировина проробки (усе дерево, НФ розкладено), для якої є ціни постачальників за рік, з їх цінами."""
    _calc, r = scenario_calc(s)
    ids = set(expand_to_ingredients(s.recipe_id, r))
    return sorted((row for row in supplier_comparison() if row["ingredient"] in ids), key=lambda row: row["name"])


@transaction.atomic
def set_supplier(s: Scenario, ingredient: Ingredient, supplier: str | None, user: User) -> ScenarioSupplier | None:
    """Проробка з іншим постачальником (docs/calc-rules.md §25): сировина в усьому дереві виробу береться за
    останньою ціною `supplier` за рік; `None` — повернути ціну собівартості. Сировини має бути в складі проробки."""
    if not supplier:
        removed = ScenarioSupplier.objects.filter(scenario=s, ingredient=ingredient).delete()[0]
        if removed:
            log(user, s, "update", after={"supplier": None, "ingredient": ingredient.pk})
        return None
    _calc, r = scenario_calc(s)
    if ingredient.pk not in expand_to_ingredients(s.recipe_id, r):
        raise DomainError(_("Цієї сировини немає в складі проробки."), "ingredient")
    row = next((x for x in supplier_prices(ingredient.pk) if x.supplier == supplier), None)
    if row is None or row.last_price is None or row.last_date is None:
        raise DomainError(
            _("У постачальника «{name}» немає цін на цю сировину за рік.").format(name=supplier), "supplier"
        )
    obj, _created = ScenarioSupplier.objects.update_or_create(
        scenario=s, ingredient=ingredient,
        defaults={"supplier": supplier, "price": row.last_price, "price_date": row.last_date},
    )  # fmt: skip
    log(user, s, "update", after={"supplier": supplier, "ingredient": ingredient.pk, "price": str(row.last_price)})
    return obj


@transaction.atomic
def save_lines(s: Scenario, lines: list[dict[str, Any]], user: User) -> None:
    check_lines(s.recipe, lines)
    s.lines.all().delete()
    ScenarioLine.objects.bulk_create(
        ScenarioLine(scenario=s, **{**ln, "pos": ln.get("pos") or i}) for i, ln in enumerate(lines, 1)
    )
    log(user, s, "update", after={"lines": len(lines)})


def _summary(c: RecipeCalc) -> dict[str, str | None]:
    s = solids_summary(c.solids100) if c.solids_complete else None
    n = c.nutrition100 if c.nutrition_complete else None  # unknown, not zero: some raw material has no nutrition facts
    return {
        "yield_g": q(c.yield_g, 1),
        "material_cost": q(c.material_cost, 2),
        "packaging_cost": q(c.packaging_cost, 2),
        "cost_per_kg": q(c.cost_per_kg, 2),
        "kcal": q(n["kcal"], 0) if n else None,
        "protein": q(n["protein"], 2) if n else None,
        "fat": q(n["fat"], 2) if n else None,
        "carbs": q(n["carbs"], 2) if n else None,
        "moisture_pct": q(s.moisture_pct, 2) if s else None,
        "fat_on_dry_pct": q(s.fat_on_dry_pct, 2) if s else None,
        "sugar_on_dry_pct": q(s.sugar_on_dry_pct, 2) if s else None,
    }


def similar_price_per_kg(recipe: Recipe) -> tuple[Decimal | None, int, str]:
    """Ціна продажу схожих виробів з 1С за 1 кг без ПДВ (медіана): тієї ж марки (лінійки), інакше тієї ж категорії.

    Повертає (ціна, скільки виробів, за чим шукали: brand | category | ""). Ціни, введені вручну, не беруться:
    невідомо, за що вони (шт чи кг)."""
    qs = Recipe.objects.filter(kind="PRODUCT", scope="PRODUCTION", actual_price__gt=0).exclude(actual_price_unit="")
    qs = qs.exclude(pk=recipe.pk).exclude(status__in=("DISCONTINUED", "ARCHIVED"))
    for by, flt in (("brand", {"brand": recipe.brand}), ("category", {"category_id": recipe.category_id})):
        if not next(iter(flt.values())):
            continue
        per_kg = [
            v
            for r in qs.filter(**flt).only("actual_price", "actual_price_unit", "piece_mass_g")
            if (v := to_basis(r.actual_price, r.actual_price_unit, "kg", r.piece_mass_g, per_unit=True)) is not None
        ]
        if per_kg:
            return median(per_kg), len(per_kg), by
    return None, 0, ""


def planned_pricing(s: Scenario, c: RecipeCalc) -> dict[str, Any]:
    """Маржа нового виробу до появи ціни в 1С (calc §30): планова ціна за 1 кг проти повної собівартості 1 кг
    проробки (накладні — як у рецептури), ціна під бажану маржу й підказка — ціна схожих виробів з 1С."""
    rec = s.recipe
    p = pricing(c, overhead_pct=rec.overhead_pct or Decimal(0), actual_price=s.planned_price)
    m, m_pct = margin(p.full_cost, s.planned_price)
    current = None
    if rec.actual_price and rec.actual_price_unit:
        current = to_basis(rec.actual_price, rec.actual_price_unit, "kg", rec.piece_mass_g, per_unit=True)
    similar, n, by = similar_price_per_kg(rec)
    return {
        "full_cost_per_kg": q(p.full_cost, 2),
        "planned_price": q(s.planned_price, 2),
        "margin_amount": q(m, 2),
        "margin_pct": q(m_pct, 2),
        "target_margin_pct": q(s.target_margin_pct, 2),
        "price_for_target": q(price_for_margin(p.full_cost, s.target_margin_pct), 2),
        "recipe_price_per_kg": q(current, 2),
        "similar_price_per_kg": q(similar, 2),
        "similar_count": n,
        "similar_by": by,
    }


def compare(s: Scenario) -> dict[str, Any]:
    """Чинна рецептура й сценарій поруч: підсумки, зміна собівартості за кг, рядки «було / стало»."""
    base = calc_recipe(s.recipe_id, DbResolver(include_lab=True))
    new, _r = scenario_calc(s)
    key = lambda ln: (ln.type, ln.ref_id)  # noqa: E731
    before = {key(ln): ln for ln in base.lines}
    after = {key(ln): ln for ln in new.lines}
    rows = []
    for k in [*after, *(k for k in before if k not in after)]:
        b, a = before.get(k), after.get(k)
        ref = a or b
        assert ref is not None
        rows.append(
            {
                "type": ref.type,
                "name": ref.name,
                "qty_before": q(b.qty, 3) if b else None,
                "qty_after": q(a.qty, 3) if a else None,
                "unit": ref.unit,
                "cost_before": q(b.cost, 2) if b else None,
                "cost_after": q(a.cost, 2) if a else None,
                "changed": b is None or a is None or b.qty != a.qty or b.cost != a.cost,
            }
        )
    base_r = DbResolver()
    suppliers = []
    for x in s.suppliers.select_related("ingredient"):
        data = base_r.ingredient(x.ingredient_id)
        before_price = data.price if data else None
        suppliers.append({
            "ingredient": x.ingredient_id, "name": x.ingredient.name, "unit": x.ingredient.unit,
            "supplier": x.supplier, "price_before": before_price, "price_after": x.price, "price_date": x.price_date,
            "change_pct": change_pct(before_price, x.price),
        })  # fmt: skip
    return {
        "scenario": s.pk,
        "suppliers": suppliers,
        "base": _summary(base),
        "scenario_totals": _summary(new),
        "cost_change_pct": q(change_pct(base.cost_per_kg, new.cost_per_kg), 2),
        "complete": new.complete,
        "lines": rows,
        "pricing": planned_pricing(s, new),
    }


# ---- write-off for trials --------------------------------------------------------------------------------------


@transaction.atomic
def create_writeoff(
    recipe: Recipe, batch_g: Decimal, user: User, scenario: Scenario | None = None, purpose: str = ""
) -> WriteOff:
    """Чернетка акта: сировина всього дерева (НФ розкладено) на заміс `batch_g` у одиницях закупівлі, з цінами."""
    if batch_g <= 0:
        raise DomainError(_("Маса заміса має бути більшою за нуль."), "batch_g")
    r: DbResolver
    if scenario is not None:
        calc, r = scenario_calc(scenario)
        yield_g = scenario.yield_g
    else:
        r = DbResolver(include_lab=True)
        calc = calc_recipe(recipe.id, r)
        yield_g = calc.yield_g
    if yield_g <= 0 or not calc.lines:
        raise DomainError(_("У рецептури немає складу або виходу: списувати нічого."))
    need = expand_to_ingredients(recipe.id, r, batch_g / yield_g)
    doc = WriteOff.objects.create(
        recipe=recipe, scenario=scenario, batch_g=batch_g, purpose=purpose[:255], created_by=user,
        date=timezone.localdate(),
    )  # fmt: skip
    rows: list[tuple[tuple[bool, bool, Decimal], WriteOffLine]] = []
    for ing_id, v in need.items():
        data = r.ingredient(ing_id)
        if data is None:
            continue
        qty = purchase_qty(v, data).quantize(Decimal("0.001"))
        price = data.price
        line = WriteOffLine(
            doc=doc, ingredient_id=ing_id, qty=qty, unit=data.unit, price=price,
            amount=(qty * price).quantize(Decimal("0.01")) if price is not None else None,
        )  # fmt: skip
        # raw materials first (by weight, then by pieces), packaging last; larger quantities first
        rows.append(((data.kind == "PACK", data.unit == "pcs", -qty), line))
    WriteOffLine.objects.bulk_create(line for _key, line in sorted(rows, key=lambda x: x[0]))
    log(user, doc, "create", after={"batch_g": str(batch_g), "lines": len(rows)})
    return doc


@transaction.atomic
def post_writeoff(doc: WriteOff, user: User) -> WriteOff:
    """Проведення акта (ідемпотентне). Номер СП-рік-NNNNN; у 1С нічого не пишеться — є файл для завантаження."""
    locked = lock_draft(doc)
    if locked is None:
        return doc
    if not locked.lines.exists():
        raise DomainError(_("В акті немає рядків."))
    mark_posted(locked, user)
    return locked


@transaction.atomic
def cancel_writeoff(doc: WriteOff, user: User) -> WriteOff:
    locked = WriteOff.objects.select_for_update().get(pk=doc.pk)
    if locked.status == "CANCELLED":
        return locked
    locked.status = "CANCELLED"
    locked.save(update_fields=["status", "updated_at"])
    log(user, locked, "cancel")
    return locked


def export_1c(doc: WriteOff) -> dict[str, Any]:
    """Файл для 1С (формат cakeerp-writeoff/1): списання сировини на дослідні роботи за GUID ТМЦ."""
    if doc.status != "POSTED":
        raise DomainError(_("Вивантажити можна лише проведений акт."))
    lines = doc.lines.select_related("ingredient")
    missing = [ln.ingredient.name for ln in lines if not ln.ingredient.external_id]
    return {
        "format": "cakeerp-writeoff/1",
        "number": doc.number,
        "date": doc.date.isoformat(),
        "recipe": doc.recipe.name,
        "purpose": doc.purpose,
        "lines": [
            {"item_guid": ln.ingredient.external_id, "name": ln.ingredient.name, "qty": str(ln.qty), "unit": ln.unit}
            for ln in lines
        ],
        "not_linked_to_1c": missing,
    }
