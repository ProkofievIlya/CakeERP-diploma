"""Розрахункове ядро: чисті функції, без Django/БД (перенесення CakeLab app/src/calc/calc.ts).

Правила: docs/calc-rules.md. Гроші, маси й відсотки — лише Decimal, ніколи float.
Відсутня ціна — не нуль: результат позначається неповним з переліком причин (issues).
"""

from __future__ import annotations

import decimal
import itertools
from dataclasses import dataclass, field
from decimal import Decimal as D
from typing import Protocol

# Intermediate values are never rounded (default context: 28 significant digits).
# Rounding is for display only: money 2 digits, g 1, kg 3, % 2 (see q()).

ZERO, ONE, HUNDRED, THOUSAND = D(0), D(1), D(100), D(1000)
KCAL = {"protein": D(4), "fat": D(9), "carbs": D(4), "fiber": D(2)}
KJ_PER_KCAL = D("4.184")
NUTRIENTS = ("protein", "fat", "carbs", "fiber")
SOLIDS = ("dry", "sugar", "fat")  # grams per 100 g: dry matter, sugar, fat (docs/calc-rules.md §Сухі речовини)
# the rest of the nutrition declaration on a label (law 2639-VIII): saturated fat, sugars, salt — grams per 100 g
DECLARATION = ("sat_fat", "sugars", "salt")


@dataclass
class IngredientData:
    id: int
    name: str
    unit: str  # kg | g | l | ml | pcs | m
    price: D | None  # per purchase unit, without VAT
    unit_mass_g: D | None  # grams in 1 purchase unit
    waste_pct: D = ZERO
    nutrition: dict[str, D] | None = None  # per 100 g
    allergens: list[str] = field(default_factory=list)
    kind: str = "RAW"
    solids: dict[str, D] | None = None  # per 100 g; None — dry matter unknown
    declaration: dict[str, D] | None = None  # per 100 g; None — saturated fat or salt unknown
    allergens_verified: bool = True  # the technologist confirmed the allergens (False — the list may be incomplete)


@dataclass
class LineInput:
    type: str  # RAW | SEMI | PACK
    qty: D
    ingredient_id: int | None = None
    semi_id: int | None = None
    unit: str | None = None  # g | pcs
    waste_pct: D | None = None

    @property
    def line_unit(self) -> str:
        return self.unit or ("pcs" if self.type == "PACK" else "g")


@dataclass
class RecipeInput:
    id: int
    name: str
    yield_g: D
    lines: list[LineInput]
    may_contain: list[str] = field(default_factory=list)
    manual_cost_per_kg: D | None = None


class Resolver(Protocol):
    def ingredient(self, id: int) -> IngredientData | None: ...
    def recipe(self, id: int) -> RecipeInput | None: ...


@dataclass
class LineCalc:
    index: int
    type: str
    name: str
    ref_id: int | None
    qty: D
    unit: str
    gross_g: D | None = None
    net_g: D | None = None
    waste_pct: D = ZERO
    unit_cost: D | None = None
    cost: D | None = None
    share: D | None = None
    issues: list[str] = field(default_factory=list)
    price: D | None = None  # purchase price of the ingredient (§19), per `price_unit` — shown next to the line cost
    price_unit: str = ""


@dataclass
class RecipeCalc:
    id: int
    name: str
    sum_net_g: D
    yield_g: D
    cooking_loss_pct: D | None
    material_cost: D
    packaging_cost: D
    cost_per_g: D | None
    cost_per_kg: D | None
    complete: bool
    approximate: bool
    nutrition_complete: bool
    nutrition100: dict[str, D]
    allergens: list[str]
    may_contain: list[str]
    issues: list[str]
    lines: list[LineCalc]
    solids100: dict[str, D] = field(default_factory=lambda: {k: ZERO for k in SOLIDS})
    solids_complete: bool = False
    declaration100: dict[str, D] = field(default_factory=lambda: {k: ZERO for k in DECLARATION})
    declaration_complete: bool = False
    # raw materials (also inside semi-finished products) whose allergens nobody confirmed: «no allergens» is not known
    allergens_unverified: list[str] = field(default_factory=list)


def q(x: D | None, places: int = 2) -> str | None:
    """Округлення для відображення/API, ROUND_HALF_UP."""
    if x is None:
        return None
    return str(x.quantize(D(1).scaleb(-places), rounding=decimal.ROUND_HALF_UP))


def pct(x: D, p: D) -> D:
    return x * p / HUNDRED


def energy(n: dict[str, D]) -> dict[str, D]:
    kcal = sum((n[k] * KCAL[k] for k in NUTRIENTS), ZERO)
    return {"kcal": kcal, "kj": kcal * KJ_PER_KCAL}


def _zero_nutr() -> dict[str, D]:
    return {k: ZERO for k in NUTRIENTS}


def _empty(id: int, issue: str, name: str = "") -> RecipeCalc:
    n = _zero_nutr()
    return RecipeCalc(
        id, name, ZERO, ZERO, None, ZERO, ZERO, None, None, False, False, False, {**n, **energy(n)}, [], [], [issue], []
    )


def calc_recipe(
    id: int, r: Resolver, memo: dict[int, RecipeCalc] | None = None, stack: tuple[int, ...] = ()
) -> RecipeCalc:
    """Рекурсивно розраховує рецептуру; цикли повідомляються як issues, а не винятки."""
    memo = {} if memo is None else memo
    if id in memo:
        return memo[id]
    rec = r.recipe(id)
    if rec is None:
        return _empty(id, f"recipe_missing:{id}")
    if id in stack:
        return _empty(id, "cycle:" + ">".join(map(str, (*stack, id))), rec.name)

    issues: list[str] = []
    complete, approximate, nutrition_complete = True, False, True
    allergens: set[str] = set()
    unverified: dict[str, None] = {}  # ordered set of names
    nutr = _zero_nutr()
    solids = {k: ZERO for k in SOLIDS}
    solids_complete = True
    decl = {k: ZERO for k in DECLARATION}
    decl_complete = True
    lines: list[LineCalc] = []
    sum_net = material = packaging = ZERO

    for index, ln in enumerate(rec.lines):
        unit = ln.line_unit
        lc = LineCalc(index, ln.type, "", None, ln.qty, unit)
        if ln.type == "SEMI":
            lc.ref_id = ln.semi_id
            sub = calc_recipe(ln.semi_id, r, memo, (*stack, id)) if ln.semi_id else _empty(0, "semi_missing")
            lc.name = sub.name
            lc.gross_g = lc.net_g = ln.qty
            cyc = next((i for i in sub.issues if "cycle:" in i), None)
            if cyc:
                lc.issues.append(cyc[cyc.index("cycle:") :])
            if sub.cost_per_g is not None:
                lc.unit_cost = sub.cost_per_g
                lc.cost = ln.qty * sub.cost_per_g
            else:
                lc.issues.append("semi_no_cost")
            if not sub.complete:
                lc.issues.append("semi_incomplete")
                complete = False
            approximate = approximate or sub.approximate
            if sub.nutrition_complete and sub.yield_g > 0:
                _add_nutr(nutr, sub.nutrition100, ln.qty)
            else:
                nutrition_complete = False
            if sub.solids_complete and sub.yield_g > 0:
                _add(solids, sub.solids100, ln.qty, SOLIDS)
            else:
                solids_complete = False
            if sub.declaration_complete and sub.yield_g > 0:
                _add(decl, sub.declaration100, ln.qty, DECLARATION)
            else:
                decl_complete = False
            allergens.update(sub.allergens)
            unverified.update(dict.fromkeys(sub.allergens_unverified))
        else:
            lc.ref_id = ln.ingredient_id
            ing = r.ingredient(ln.ingredient_id) if ln.ingredient_id else None
            if ing is None:
                lc.issues.append("ingredient_missing")
            else:
                lc.name = ing.name
                lc.price, lc.price_unit = ing.price, ing.unit
                allergens.update(ing.allergens)
                if ln.type != "PACK" and not ing.allergens_verified:
                    unverified[ing.name] = None
                if ln.type == "PACK":
                    # packaging: cost only, no mass / nutrition (CakeLab D-021)
                    if ing.price is not None:
                        lc.unit_cost = (
                            ing.price if unit == "pcs" or not ing.unit_mass_g else ing.price / ing.unit_mass_g
                        )
                        lc.cost = ln.qty * lc.unit_cost
                    else:
                        lc.issues.append("price_missing")
                else:
                    lc.waste_pct = ln.waste_pct if ln.waste_pct is not None else ing.waste_pct
                    if unit == "pcs":
                        lc.gross_g = ln.qty * ing.unit_mass_g if ing.unit_mass_g else None
                        if ing.price is not None:
                            lc.unit_cost = ing.price if ing.unit == "pcs" or ing.unit_mass_g else None
                            lc.cost = ln.qty * lc.unit_cost if lc.unit_cost is not None else None
                    else:
                        lc.gross_g = ln.qty
                        if ing.price is not None and ing.unit_mass_g and ing.unit_mass_g > 0:
                            lc.unit_cost = ing.price / ing.unit_mass_g
                            lc.cost = ln.qty * lc.unit_cost
                        elif ing.price is not None:
                            lc.issues.append("unit_conversion_missing")
                    if ing.price is None:
                        lc.issues.append("price_missing")
                    if lc.gross_g:
                        lc.net_g = lc.gross_g - pct(lc.gross_g, lc.waste_pct)
                        if ing.nutrition:
                            _add_nutr(nutr, ing.nutrition, lc.net_g)
                        else:
                            nutrition_complete = False
                        if ing.solids:
                            _add(solids, ing.solids, lc.net_g, SOLIDS)
                        else:
                            solids_complete = False
                        if ing.declaration:
                            _add(decl, ing.declaration, lc.net_g, DECLARATION)
                        else:
                            decl_complete = False
                    else:
                        lc.issues.append("mass_unknown")
                        nutrition_complete = solids_complete = decl_complete = False
        if lc.cost is None:
            complete = False
        if ln.type == "PACK":
            packaging += lc.cost or ZERO
        else:
            material += lc.cost or ZERO
            sum_net += lc.net_g or ZERO
        issues.extend(f"{index + 1}:{i}" for i in lc.issues)
        lines.append(lc)

    for lc in lines:
        if lc.type != "PACK" and lc.cost is not None and material > 0:
            lc.share = lc.cost * HUNDRED / material

    cost_per_g: D | None = None
    y = rec.yield_g
    if not rec.lines and rec.manual_cost_per_kg is not None:
        cost_per_g = rec.manual_cost_per_kg / THOUSAND
        material = cost_per_g * y if y > 0 else rec.manual_cost_per_kg
        approximate, nutrition_complete = True, False
        issues.append("manual_cost")
    elif not rec.lines:
        complete = False
        issues.append("no_lines")
    if y <= 0:
        issues.append("yield_invalid")
        complete = False
    elif cost_per_g is None and rec.lines and _any_cost(lines):
        cost_per_g = material / y  # §20: no priced line at all → unknown, never 0
    if sum_net > 0 and y > sum_net:
        issues.append("yield_gt_sum_net")

    n100 = {k: v * HUNDRED / y for k, v in nutr.items()} if y > 0 else _zero_nutr()
    if not rec.lines or y <= 0:
        solids_complete = False
    # baking loses water only: dry matter, sugar and fat of the batch are spread over the yield
    s100 = {k: v * HUNDRED / y for k, v in solids.items()} if y > 0 else {k: ZERO for k in SOLIDS}
    d100 = {k: v * HUNDRED / y for k, v in decl.items()} if y > 0 else {k: ZERO for k in DECLARATION}
    if solids_complete and s100["dry"] > HUNDRED:
        issues.append("yield_lt_dry")  # more dry matter than product: the yield is too small
    res = RecipeCalc(
        id=id,
        name=rec.name,
        sum_net_g=sum_net,
        yield_g=y,
        cooking_loss_pct=(sum_net - y) * HUNDRED / sum_net if sum_net > 0 and y > 0 else None,
        material_cost=material,
        packaging_cost=packaging,
        cost_per_g=cost_per_g,
        cost_per_kg=cost_per_g * THOUSAND if cost_per_g is not None else None,
        complete=complete,
        approximate=approximate,
        nutrition_complete=nutrition_complete,
        nutrition100={**n100, **energy(n100)},
        allergens=sorted(allergens),
        may_contain=sorted(set(rec.may_contain) - allergens),
        issues=issues,
        lines=lines,
        solids100=s100,
        solids_complete=solids_complete,
        declaration100=d100,
        declaration_complete=decl_complete and bool(rec.lines) and y > 0,
        allergens_unverified=list(unverified),
    )
    memo[id] = res
    return res


def _add_nutr(acc: dict[str, D], per100: dict[str, D], grams: D) -> None:
    _add(acc, per100, grams, NUTRIENTS)


def _add(acc: dict[str, D], per100: dict[str, D], grams: D, keys: tuple[str, ...]) -> None:
    k = grams / HUNDRED
    for n in keys:
        acc[n] += (per100.get(n) or ZERO) * k


@dataclass
class Solids:
    dry_pct: D
    moisture_pct: D
    fat_pct: D
    sugar_pct: D
    fat_on_dry_pct: D | None
    sugar_on_dry_pct: D | None


def solids_summary(s100: dict[str, D]) -> Solids:
    """Показники виробу на 100 г: СР, вологість = 100 − СР, жир і цукор на сухі речовини (× 100 / СР).

    Формула з розрахункових листів технолога: Ж/СР = жир × 100 / СР. Сухих речовин немає — частки на СР None.
    """
    dry = s100["dry"]
    return Solids(
        dry_pct=dry,
        moisture_pct=HUNDRED - dry,
        fat_pct=s100["fat"],
        sugar_pct=s100["sugar"],
        fat_on_dry_pct=s100["fat"] * HUNDRED / dry if dry > 0 else None,
        sugar_on_dry_pct=s100["sugar"] * HUNDRED / dry if dry > 0 else None,
    )


@dataclass
class Pricing:
    basis: str  # pcs | kg
    material: D | None
    overhead: D | None
    packaging: D | None
    full_cost: D | None
    recommended_price: D | None
    actual_price: D | None
    margin_amount: D | None
    margin_pct: D | None


def _any_cost(lines: list[LineCalc]) -> bool:
    """Чи має партія хоч один оцінений рядок сировини чи НФ (§20); партія лише з пакування — так."""
    material = [lc for lc in lines if lc.type != "PACK"]
    return not material or any(lc.cost is not None for lc in material)


def pricing(
    c: RecipeCalc,
    *,
    overhead_pct: D = ZERO,
    markup_pct: D = ZERO,
    piece_mass_g: D | None = None,
    pcs_per_batch: D | None = None,
    actual_price: D | None = None,
    price_unit: str = "",
) -> Pricing:
    """Юніт-економіка за штуку (якщо задано дані штуки) або за кг.

    `price_unit` — одиниця ціни продажу (pcs | kg, з 1С); порожньо — ціна вже в одиниці розрахунку (§28)."""
    yield_kg = c.yield_g / THOUSAND
    basis, material, packaging = "kg", None, None
    if c.cost_per_g is None and pcs_per_batch and pcs_per_batch > 0:
        basis = "pcs"  # nothing priced (§20): the cost per piece is unknown, not 0
    elif pcs_per_batch and pcs_per_batch > 0:
        basis = "pcs"
        material = c.material_cost / pcs_per_batch
        packaging = c.packaging_cost / pcs_per_batch
    elif piece_mass_g and piece_mass_g > 0 and c.cost_per_g is not None:
        basis = "pcs"
        material = c.cost_per_g * piece_mass_g
        pcs = c.yield_g / piece_mass_g
        packaging = c.packaging_cost / pcs if pcs > 0 else ZERO
    elif yield_kg > 0:
        material = c.cost_per_kg
        packaging = c.packaging_cost / yield_kg
    price = actual_price if actual_price and actual_price > 0 else None
    price = to_basis(price, price_unit, basis, piece_mass_g, per_unit=True)
    if material is None or packaging is None:
        return Pricing(basis, material, None, packaging, None, None, price, None, None)
    overhead = pct(material, overhead_pct)
    full = material + overhead + packaging
    rec = full + pct(full, markup_pct)
    m, m_pct = margin(full, price)
    return Pricing(basis, material, overhead, packaging, full, rec, price, m, m_pct)


def expand_to_ingredients(
    id: int, r: Resolver, k: D = ONE, acc: dict[int, dict[str, D]] | None = None, stack: tuple[int, ...] = ()
) -> dict[int, dict[str, D]]:
    """Потреба в сировині: НФ рекурсивно розкладаються до сировини (грами / штуки)."""
    acc = {} if acc is None else acc
    rec = r.recipe(id)
    if rec is None or id in stack:
        return acc
    for ln in rec.lines:
        if ln.type == "SEMI" and ln.semi_id:
            sub = r.recipe(ln.semi_id)
            if sub and sub.yield_g > 0:
                expand_to_ingredients(ln.semi_id, r, k * ln.qty / sub.yield_g, acc, (*stack, id))
        elif ln.ingredient_id:
            cur = acc.setdefault(ln.ingredient_id, {"gross_g": ZERO, "pcs": ZERO})
            cur["pcs" if ln.line_unit == "pcs" else "gross_g"] += ln.qty * k
    return acc


def purchase_qty(need: dict[str, D], ing: IngredientData) -> D:
    """Потреба {gross_g, pcs} в одиницях закупівлі: г → одиниці через масу одиниці (1000 г, якщо не задано),
    штуки → через масу штуки. Без маси штуки грамовий залишок для штучної сировини не враховується."""
    if ing.unit == "pcs":
        return need["pcs"] + (need["gross_g"] / ing.unit_mass_g if ing.unit_mass_g else ZERO)
    grams = need["gross_g"] + (need["pcs"] * ing.unit_mass_g if ing.unit_mass_g else ZERO)
    return grams / (ing.unit_mass_g or THOUSAND)


@dataclass
class CostFactor:
    ingredient_id: int
    name: str
    qty: D  # purchase units per 1 kg of product (current composition)
    unit: str
    price_from: D | None
    price_to: D | None
    effect: D | None  # change of cost per 1 kg caused by this price; None — a price is unknown


def cost_factors(id: int, before: Resolver, after: Resolver) -> list[CostFactor]:
    """Чому змінилася собівартість 1 кг: внесок зміни ціни кожної сировини за чинним складом.

    Склад (НФ розкладено до сировини) — з `after`; `внесок = кількість на 1 кг × (ціна_після − ціна_до)`.
    Пакування не входить (воно не частина собівартості 1 кг). Сортування — за модулем внеску, невідомі в кінці.
    """
    rec = after.recipe(id)
    if rec is None or rec.yield_g <= 0:
        return []
    out = []
    for ing_id, need in expand_to_ingredients(id, after, THOUSAND / rec.yield_g).items():
        a, b = after.ingredient(ing_id), before.ingredient(ing_id)
        if a is None or a.kind == "PACK":
            continue
        qty = purchase_qty(need, a)
        p0 = b.price if b else None
        effect = qty * (a.price - p0) if a.price is not None and p0 is not None else None
        out.append(CostFactor(ing_id, a.name, qty, a.unit, p0, a.price, effect))
    out.sort(key=lambda f: (f.effect is None, -abs(f.effect or ZERO), f.name))
    return out


def label_composition(id: int, r: Resolver) -> list[tuple[int, D]]:
    """Склад для етикетки: НФ розкладено до сировини, маса нетто в момент закладки, за спаданням.

    Нетто = брутто × (1 − відходи/100); штучна сировина — через масу штуки (невідома маса → 0 г, у кінці
    списку). Пакування не входить. Сортування стабільне: за рівної маси — за id.
    """
    need = expand_to_ingredients(id, r)
    out: list[tuple[int, D]] = []
    for ing_id, v in need.items():
        ing = r.ingredient(ing_id)
        if ing is None or ing.kind == "PACK":
            continue
        gross = v["gross_g"] + (v["pcs"] * ing.unit_mass_g if ing.unit_mass_g else ZERO)
        out.append((ing_id, gross - pct(gross, ing.waste_pct)))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out


@dataclass
class PlanLine:
    type: str
    ref_id: int | None
    name: str
    qty: D  # grams or pieces for the batch
    unit: str


@dataclass
class PlanSection:
    recipe_id: int
    name: str
    need_g: D  # how much of this recipe the batch needs
    k: D  # need / yield of the recipe
    lines: list[PlanLine]


def production_plan(id: int, r: Resolver, target_g: D) -> list[PlanSection]:
    """Робоча рецептура для лінії: виріб на `target_g` і кожен НФ дерева на сумарну потребу, окремими розділами.

    Потреба НФ збирається з усіх місць дерева (один крем у двох НФ — один розділ). Порядок топологічний:
    кожна рецептура стоїть перед НФ, які вона використовує. Цикли пропускаються (їх ловить calc_recipe).
    """
    post: list[int] = []
    visited: set[int] = set()

    def visit(rid: int, stack: tuple[int, ...]) -> None:
        if rid in visited or rid in stack:
            return  # already placed, or a cycle
        rec = r.recipe(rid)
        for ln in rec.lines if rec else []:
            if ln.type == "SEMI" and ln.semi_id:
                visit(ln.semi_id, (*stack, rid))
        visited.add(rid)
        post.append(rid)

    visit(id, ())
    order = post[::-1]  # every recipe comes before the semis it uses
    need: dict[int, D] = {rid: ZERO for rid in order}
    need[id] = target_g
    for rid in order:
        rec = r.recipe(rid)
        if rec is None or rec.yield_g <= 0:
            continue
        k = need[rid] / rec.yield_g
        for ln in rec.lines:
            if ln.type == "SEMI" and ln.semi_id in need and ln.semi_id != rid:
                need[ln.semi_id] += ln.qty * k
    sections = []
    for rid in order:
        rec = r.recipe(rid)
        if rec is None or rec.yield_g <= 0:
            continue
        k = need[rid] / rec.yield_g
        lines = []
        for ln in rec.lines:
            if ln.type == "SEMI":
                sub = r.recipe(ln.semi_id) if ln.semi_id else None
                name = sub.name if sub else ""
                ref = ln.semi_id
            else:
                ing = r.ingredient(ln.ingredient_id) if ln.ingredient_id else None
                name = ing.name if ing else ""
                ref = ln.ingredient_id
            lines.append(PlanLine(ln.type, ref, name, ln.qty * k, ln.line_unit))
        sections.append(PlanSection(rid, rec.name, need[rid], k, lines))
    return sections


def ean_valid(code: str) -> bool:
    """Контрольна цифра EAN-8 / EAN-13 / GTIN-14 (GS1): вага 3 і 1 справа наліво, без контрольної цифри."""
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in code]
    body, check = digits[:-1], digits[-1]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def find_cycle(parent_id: int, child_id: int, r: Resolver) -> list[int] | None:
    """Шлях циклу, якби НФ `child_id` додали в рецептуру `parent_id`, інакше None."""

    def visit(rid: int, path: list[int]) -> list[int] | None:
        if rid == parent_id:
            return [*path, rid]
        rec = r.recipe(rid)
        if rec is None or rid in path:
            return None
        for ln in rec.lines:
            if ln.type == "SEMI" and ln.semi_id:
                found = visit(ln.semi_id, [*path, rid])
                if found:
                    return found
        return None

    return visit(child_id, [parent_id])


def ingredient_stock_qty(gross_g: D, pcs: D, grams_per_unit: D | None) -> D | None:
    """Потреба в сировині → одиниці закупівлі (складу). Грами перераховуються через масу однієї одиниці; штука — це одна
    одиниця закупівлі, так само, як calc_recipe оцінює рядок у штуках. None = маса одиниці невідома."""
    if gross_g and not grams_per_unit:
        return None
    return (gross_g / grams_per_unit if gross_g and grams_per_unit else ZERO) + pcs


def round_up_qty(qty: D) -> D:
    """Кількості складу мають 3 знаки після коми; додатна потреба округлюється вгору, щоб не стати нулем."""
    return qty.quantize(D("0.001"), rounding=decimal.ROUND_CEILING)


def onec_norm(qty: D, coefficient: D | None, formula_qty: D | None, defect_pct: D | None) -> tuple[D, D | None]:
    """Норма з регістру 1С «Нормативы по ТМЦ» → (брутто на 1 од. продукції в одиницях ТМЦ, відходи %).

    Так само, як рахує конфігурація 1С підприємства (БюджетПроизводства.ЗаполнитьНормы): норма = значення «Формулы»,
    обчислене в 1С, якщо формула задана; інакше «Кво» / «Коэффициент» (коефіцієнт 0 → «Кво»). Брак додається
    зверху: брутто = норма × (1 + брак/100). У програмі брутто зменшується на відходи, тож брак переводиться
    у відходи так, щоб нетто дорівнювало нормі: відходи = брак × 100 / (100 + брак).
    """
    if formula_qty is not None:
        norm = formula_qty
    elif coefficient:
        norm = qty / coefficient
    else:
        norm = qty
    if not defect_pct:
        return norm, (ZERO if defect_pct is not None else None)
    return norm + pct(norm, defect_pct), defect_pct * HUNDRED / (HUNDRED + defect_pct)


def scale_lines(c: RecipeCalc, k: D) -> list[dict]:
    """Масштабування розрахованої рецептури з коефіцієнтом k (сама рецептура не змінюється)."""
    return [
        {
            "name": l.name,
            "type": l.type,
            "unit": l.unit,
            "qty": l.qty * k,
            "gross_g": l.gross_g * k if l.gross_g is not None else None,
            "net_g": l.net_g * k if l.net_g is not None else None,
            "cost": l.cost * k if l.cost is not None else None,
        }
        for l in c.lines
    ]


def diameter_factor(d_from: D, d_to: D, h_from: D | None = None, h_to: D | None = None) -> D:
    """Коефіцієнт перерахунку круглого торта під інший діаметр: маса пропорційна обʼєму циліндра,
    тож `k = (D₂ / D₁)² × (H₂ / H₁)`; висота не задана — вважається незмінною."""
    if d_from <= 0 or d_to <= 0:
        raise ValueError("diameter must be positive")
    k = (d_to / d_from) ** 2
    if h_from is not None and h_to is not None:
        if h_from <= 0 or h_to <= 0:
            raise ValueError("height must be positive")
        k *= h_to / h_from
    return k


def resize_qty(line_type: str, qty: D, k: D) -> D:
    """Норма рядка після перерахунку виробу з коефіцієнтом k: сировина й НФ множаться на k, пакування — ні
    (на один торт так само одна коробка й одна етикетка)."""
    return qty if line_type == "PACK" else qty * k


# ---- price and cost dynamics (analytics) ---------------------------------------------------------------------------


def change_pct(first: D | None, last: D | None) -> D | None:
    """Зміна значення у відсотках: (останнє / перше − 1) × 100; невідома, якщо невідоме будь-яке значення або
    перше дорівнює нулю."""
    if first is None or last is None or not first:
        return None
    return (last / first - 1) * HUNDRED


def cost_watch(base: D | None, now: D, threshold_pct: D) -> tuple[D, D | None]:
    """Стеження за собівартістю 1 кг: повертає нову базу й відсоток росту, якщо про нього треба сповістити.

    Бази ще немає → база = поточна, без сповіщення. Ріст від бази ≥ порогу → сповіщення, база = поточна (про той
    самий ріст не нагадуємо вдруге). Інакше база = мінімум (бази, поточної): поступовий ріст від найнижчої ціни
    накопичується й теж буде помічений.
    """
    if base is None or base <= 0:
        return now, None
    rise = change_pct(base, now)
    if rise is not None and rise >= threshold_pct:
        return now, rise
    return min(base, now), None


# ---- technological card: raw materials × semi-finished products (the technologist's «тех карта» sheet) ------------


@dataclass
class MatrixColumn:
    title: str
    semi_id: int | None  # None — raw materials put straight into the product (decoration, filling...)
    output_g: D  # how much of this semi-finished product goes into the batch (row «Вихід»)


@dataclass
class MatrixRow:
    ingredient_id: int
    name: str
    dry_pct: D | None
    fat_pct: D | None
    sugar_pct: D | None
    by_column: list[D]  # net grams at laying, per column
    total_g: D = ZERO
    dry_g: D | None = None
    fat_g: D | None = None
    sugar_g: D | None = None


@dataclass
class TechMatrix:
    columns: list[MatrixColumn]
    rows: list[MatrixRow]
    column_totals: list[D]  # «Разом» per column: raw materials, net
    total_g: D
    dry_g: D | None  # None — dry matter is not filled for every raw material
    fat_g: D | None
    sugar_g: D | None
    yield_g: D
    fat_on_dry_pct: D | None
    sugar_on_dry_pct: D | None


def tech_matrix(id: int, r: Resolver) -> TechMatrix:
    """Рецептура для техкарти за зразком технолога: рядки — сировина, колонки — напівфабрикати першого рівня
    (вкладені НФ розкладено в колонку свого НФ) і окрема колонка для сировини, що йде прямо у виріб.

    Кількості — нетто в момент закладки на партію (`брутто × (1 − відходи/100)`, штучна — через масу штуки).
    У сухих = натура × СР/100, жир і цукор — натура × %/100. Жир і цукор на СР = факт × 100 / СР. Пакування не входить.
    """
    rec = r.recipe(id)
    columns: list[MatrixColumn] = []
    parts: list[dict[int, dict[str, D]]] = []
    direct: dict[int, dict[str, D]] = {}
    for ln in rec.lines if rec else []:
        if ln.type == "PACK":
            continue
        if ln.type == "SEMI" and ln.semi_id:
            sub = r.recipe(ln.semi_id)
            if sub is None or sub.yield_g <= 0:
                continue
            columns.append(MatrixColumn(sub.name, sub.id, ln.qty))
            parts.append(expand_to_ingredients(sub.id, r, ln.qty / sub.yield_g, None, (id,)))
        elif ln.ingredient_id:
            cur = direct.setdefault(ln.ingredient_id, {"gross_g": ZERO, "pcs": ZERO})
            cur["pcs" if ln.line_unit == "pcs" else "gross_g"] += ln.qty
    if direct:
        direct_net = sum((v["gross_g"] for v in direct.values()), ZERO)
        columns.append(MatrixColumn("Сировина у виріб", None, direct_net))
        parts.append(direct)
    rows: dict[int, MatrixRow] = {}
    for col, part in enumerate(parts):
        for ing_id, v in part.items():
            ing = r.ingredient(ing_id)
            if ing is None or ing.kind == "PACK":
                continue
            row = rows.get(ing_id)
            if row is None:
                s = ing.solids or {}
                row = rows[ing_id] = MatrixRow(
                    ing_id, ing.name, s.get("dry"), (ing.nutrition or {}).get("fat"), s.get("sugar"),
                    [ZERO] * len(parts),
                )  # fmt: skip
            gross = v["gross_g"] + (v["pcs"] * ing.unit_mass_g if ing.unit_mass_g else ZERO)
            row.by_column[col] += gross - pct(gross, ing.waste_pct)
    dry: D | None = ZERO
    fat: D | None = ZERO
    sugar: D | None = ZERO
    for row in rows.values():
        row.total_g = sum(row.by_column, ZERO)
        row.dry_g = pct(row.total_g, row.dry_pct) if row.dry_pct is not None else None
        row.fat_g = pct(row.total_g, row.fat_pct) if row.fat_pct is not None else None
        row.sugar_g = pct(row.total_g, row.sugar_pct) if row.sugar_pct is not None else None
        dry = dry + row.dry_g if dry is not None and row.dry_g is not None else None
        fat = fat + row.fat_g if fat is not None and row.fat_g is not None else None
        sugar = sugar + row.sugar_g if sugar is not None and row.sugar_g is not None else None
    ordered = list(rows.values())  # order of the recipe, as in the technologist's card
    totals = [sum((row.by_column[i] for row in ordered), ZERO) for i in range(len(parts))]
    return TechMatrix(
        columns=columns,
        rows=ordered,
        column_totals=totals,
        total_g=sum(totals, ZERO),
        dry_g=dry,
        fat_g=fat,
        sugar_g=sugar,
        yield_g=rec.yield_g if rec else ZERO,
        fat_on_dry_pct=fat * HUNDRED / dry if fat is not None and dry else None,
        sugar_on_dry_pct=sugar * HUNDRED / dry if sugar is not None and dry else None,
    )


# ---- purchase price units (docs/calc-rules.md §19) ----------------------------------------------------------------

UNIT_OUTLIER_RATIO = D(5)  # a price 5 times above or below the usual one is a price for another unit (a pack, a piece)
UNIT_MIN_PRICES = 3  # fewer prices — the usual price of the ingredient is not known yet


def typical_price(prices: list[D]) -> D | None:
    """Звичайна ціна сировини — медіана її цін (не середнє: кілька цін за упаковку його не зсувають).
    Цін менше за `UNIT_MIN_PRICES` або всі нульові → невідома."""
    vals = sorted(p for p in prices if p > 0)
    if len(vals) < UNIT_MIN_PRICES:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def unit_outlier(price: D, typical: D | None, ratio: D = UNIT_OUTLIER_RATIO) -> bool:
    """Ціна схожа на ціну в іншій одиниці: у `ratio` разів і більше вища або нижча за звичайну.
    Звичайна невідома або ціна нульова → не перевіряється."""
    if typical is None or typical <= 0 or price <= 0:
        return False
    return price >= typical * ratio or price * ratio <= typical


def pack_unit_price(source_price: D, pack_qty: D) -> D:
    """Ціна за одиницю закупівлі з ціни за упаковку: `ціна = ціна_упаковки / одиниць_в_упаковці`."""
    if pack_qty <= 0:
        raise ValueError("pack quantity must be positive")
    return source_price / pack_qty


@dataclass
class SignoffLine:
    type: str  # RAW | SEMI | PACK
    name: str
    unit: str  # kg | pcs
    qty: D  # per 1 unit of the product, per 1 kg of the semi-product output
    price: D | None = None  # per kg or per piece; None — not priced
    cost: D | None = None


@dataclass
class SignoffSemi:
    id: int
    name: str
    lines: list[SignoffLine]
    total_kg: D  # «Ітого»: what goes into the bowl for 1 kg of output
    yield_kg: D = ONE


@dataclass
class SignoffCard:
    basis: str  # pcs | kg
    lines: list[SignoffLine]
    total: D | None  # «Вартість разом»: None — nothing priced (§20)
    complete: bool
    semis: list[SignoffSemi]


def _per_unit(lc: LineCalc, k: D) -> SignoffLine:
    kg = lc.unit == "g"
    return SignoffLine(
        type=lc.type,
        name=lc.name,
        unit="kg" if kg else "pcs",
        qty=lc.qty * k / THOUSAND if kg else lc.qty * k,
        price=(lc.unit_cost * THOUSAND if kg else lc.unit_cost) if lc.unit_cost is not None else None,
        cost=lc.cost * k if lc.cost is not None else None,
    )


def signoff_card(id: int, r: Resolver, *, piece_mass_g: D | None = None, pcs_per_batch: D | None = None) -> SignoffCard:
    """Калькуляція «на підпис» (§21): склад на 1 шт (або 1 кг) з цінами й сумами і розшифровка кожного НФ дерева
    на 1 кг виходу — норми без цін, «Ітого» (закладка) і «Вихід»."""
    c = calc_recipe(id, r)
    basis, k = "kg", ZERO
    if pcs_per_batch and pcs_per_batch > 0:
        basis, k = "pcs", ONE / pcs_per_batch
    elif piece_mass_g and piece_mass_g > 0 and c.yield_g > 0:
        basis, k = "pcs", piece_mass_g / c.yield_g
    elif c.yield_g > 0:
        k = THOUSAND / c.yield_g
    lines = [_per_unit(lc, k) for lc in c.lines]
    priced = [ln.cost for ln in lines if ln.cost is not None]
    total = sum(priced, ZERO) if priced and c.cost_per_g is not None else None
    complete = c.complete and total is not None and all(ln.cost is not None for ln in lines)

    semis: list[SignoffSemi] = []
    seen: set[int] = {id}

    def walk(calc: RecipeCalc) -> None:
        for lc in calc.lines:
            if lc.type != "SEMI" or lc.ref_id is None or lc.ref_id in seen:
                continue
            seen.add(lc.ref_id)
            sub = calc_recipe(lc.ref_id, r)
            per_kg = THOUSAND / sub.yield_g if sub.yield_g > 0 else ZERO
            sub_lines = [_per_unit(x, per_kg) for x in sub.lines]
            for ln in sub_lines:
                ln.price = ln.cost = None  # the breakdown is norms only, like the technologist's card
            total_kg = sum((ln.qty for ln in sub_lines if ln.type != "PACK" and ln.unit == "kg"), ZERO)
            semis.append(SignoffSemi(sub.id, sub.name, sub_lines, total_kg))
            walk(sub)

    walk(c)
    return SignoffCard(basis, lines, total, complete, semis)


# ---- suppliers: price comparison, cost effect, price stability (docs/calc-rules.md §22–§24) -----------------------

STABLE_CV_PCT = D(5)  # a supplier's prices vary less than this (coefficient of variation) — stable
VOLATILE_CV_PCT = D(15)  # this much and more — volatile


def monthly_usage(outputs: dict[int, D], r: Resolver) -> dict[int, D]:
    """Потреба в сировині за місяць в одиницях закупівлі: Σ (кількість на 1 кг виробу × випуск, кг/міс).

    `outputs` — середній випуск виробу за місяць у кг (§13, дані 1С). НФ розкладено до сировини; пакування
    не входить (його не рахують у кг). Виріб з виходом 0 або невідомий — пропускається.
    """
    usage: dict[int, D] = {}
    for rid, kg in outputs.items():
        rec = r.recipe(rid)
        if rec is None or rec.yield_g <= 0 or kg <= 0:
            continue
        for ing_id, need in expand_to_ingredients(rid, r, kg * THOUSAND / rec.yield_g).items():
            ing = r.ingredient(ing_id)
            if ing is None or ing.kind == "PACK":
                continue
            usage[ing_id] = usage.get(ing_id, ZERO) + purchase_qty(need, ing)
    return usage


def supplier_effect(qty: D | None, current: D | None, alt: D | None) -> D | None:
    """Зміна витрат, якщо купувати сировину за ціною `alt` замість ціни собівартості `current`:
    `qty × (alt − current)`. Від'ємна — економія. `qty` — одиниць закупівлі (на 1 кг виробу чи за місяць).
    Невідома будь-яка величина → невідома (не нуль)."""
    if qty is None or current is None or alt is None:
        return None
    return qty * (alt - current)


@dataclass
class PriceStability:
    count: int
    mean: D | None
    cv_pct: D | None  # coefficient of variation: standard deviation / mean × 100
    rises: int  # how many times the next purchase was dearer than the previous one
    falls: int
    max_rise_pct: D | None  # the largest single rise
    change_pct: D | None  # first → last
    level: str  # STABLE, MODERATE, VOLATILE; UNKNOWN — fewer than 2 prices


def stability_level(cv_pct: D | None) -> str:
    """Оцінка стабільності за коефіцієнтом варіації: < 5 % — стабільна, < 15 % — помірна, інакше — нестабільна."""
    if cv_pct is None:
        return "UNKNOWN"
    if cv_pct < STABLE_CV_PCT:
        return "STABLE"
    return "MODERATE" if cv_pct < VOLATILE_CV_PCT else "VOLATILE"


def price_stability(prices: list[D]) -> PriceStability:
    """Стабільність цін постачальника на одну сировину; `prices` — у порядку закупівель (дата, потім запис).

    `середня = Σ / n`, `σ = √(Σ(ціна − середня)² / n)`, `КВ = σ / середня × 100`. Підвищення — закупівля дорожча за
    попередню; найбільше підвищення — `max(change_pct(попередня, наступна))`. Менше двох цін або середня 0 →
    КВ невідомий, оцінка UNKNOWN.
    """
    vals = [p for p in prices if p is not None]
    n = len(vals)
    if n == 0:
        return PriceStability(0, None, None, 0, 0, None, None, "UNKNOWN")
    mean = sum(vals, start=ZERO) / n
    cv = None
    if n >= 2 and mean > 0:
        var = sum(((p - mean) ** 2 for p in vals), start=ZERO) / n
        cv = var.sqrt() / mean * HUNDRED
    rises = falls = 0
    max_rise: D | None = None
    for prev, nxt in itertools.pairwise(vals):
        if nxt > prev:
            rises += 1
            step = change_pct(prev, nxt)
            if step is not None and (max_rise is None or step > max_rise):
                max_rise = step
        elif nxt < prev:
            falls += 1
    return PriceStability(n, mean, cv, rises, falls, max_rise, change_pct(vals[0], vals[-1]), stability_level(cv))


# ---- sale prices from 1C and margin risk (docs/calc-rules.md §28–§29) ---------------------------------------------


def to_basis(value: D | None, unit: str | None, basis: str, piece_mass_g: D | None, *, per_unit: bool) -> D | None:
    """Переводить величину з одиниці `unit` (pcs | kg; порожньо — уже в одиниці розрахунку) в `basis` (§28).

    `per_unit=True` — ціна за одиницю (₴/кг → ₴/шт множиться на масу 1 шт), `False` — кількість (кг → шт
    ділиться на масу 1 шт). Невідома маса 1 шт чи одиниця → None, а не ціна «як є»."""
    if value is None:
        return None
    if not unit or unit == basis:
        return value
    if piece_mass_g is None or piece_mass_g <= 0 or {unit, basis} != {"pcs", "kg"}:
        return None
    kg_per_pcs = piece_mass_g / THOUSAND
    if unit == "kg":  # → pcs
        return value * kg_per_pcs if per_unit else value / kg_per_pcs
    return value / kg_per_pcs if per_unit else value * kg_per_pcs  # pcs → kg


def net_of_vat(price: D | None, vat_included: bool, vat_pct: D) -> D | None:
    """Ціна без ПДВ (§28): ціна типу «з ПДВ» ділиться на `1 + ставка / 100`; собівартість теж без ПДВ."""
    if price is None or not vat_included:
        return price
    return price / (ONE + vat_pct / HUNDRED)


def margin(full_cost: D | None, price: D | None) -> tuple[D | None, D | None]:
    """Маржа й % маржі (§6): `ціна − повна`, `маржа / ціна × 100`; ціна 0 чи невідома собівартість → невідомо."""
    if full_cost is None or price is None or price <= 0:
        return None, None
    m = price - full_cost
    return m, m * HUNDRED / price


@dataclass
class MarginRisk:
    level: str  # LOSS — збиток уже зараз, RISK — збиток після подорожчання, OK, UNKNOWN — немає ціни чи собівартості
    margin_amount: D | None
    margin_pct: D | None
    extra_cost: D | None  # на скільки зросте повна собівартість одиниці
    margin_after: D | None
    margin_after_pct: D | None
    breakeven_pct: D | None  # на скільки % може подорожчати сировина до нульової маржі (мінус — збиток уже є)
    monthly_margin: D | None  # маржа × випуск за місяць
    monthly_extra_cost: D | None  # подорожчання × випуск за місяць


def margin_risk(p: Pricing, raise_pct: D, *, include_pack: bool = False, monthly_qty: D | None = None) -> MarginRisk:
    """Що буде з маржею, якщо сировина (і, за бажанням, пакування) подорожчає на `raise_pct` % (§29).

    Накладні — відсоток від сировини, тому ростуть разом з нею: `база = сировина + накладні (+ пакування)`,
    `подорожчання = база × % / 100`, `маржа після = ціна − повна − подорожчання`, `запас = (ціна − повна) / база ×
    100`. `monthly_qty` — випуск за місяць в одиниці розрахунку (шт чи кг). Невідоме → None, не нуль."""
    m, m_pct = margin(p.full_cost, p.actual_price)
    if m is None or p.actual_price is None or p.material is None:
        return MarginRisk("UNKNOWN", None, None, None, None, None, None, None, None)
    base = p.material + (p.overhead or ZERO) + ((p.packaging or ZERO) if include_pack else ZERO)
    extra = base * raise_pct / HUNDRED
    after = m - extra
    after_pct = after * HUNDRED / p.actual_price
    breakeven = m * HUNDRED / base if base > 0 else None
    level = "LOSS" if m < 0 else ("RISK" if after < 0 else "OK")
    monthly = m * monthly_qty if monthly_qty is not None else None
    monthly_extra = extra * monthly_qty if monthly_qty is not None else None
    return MarginRisk(level, m, m_pct, extra, after, after_pct, breakeven, monthly, monthly_extra)


def price_for_margin(full_cost: D | None, margin_pct: D | None) -> D | None:
    """Ціна, за якої маржа буде `margin_pct` % від ціни (§30): `повна / (1 − маржа / 100)`; маржа ≥ 100 % — ні."""
    if full_cost is None or margin_pct is None or margin_pct >= HUNDRED:
        return None
    return full_cost / (ONE - margin_pct / HUNDRED)


def median(values: list[D]) -> D | None:
    """Медіана (для ціни схожих виробів: одна дуже дорога позиція не зсуває підказку)."""
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        return None
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2
