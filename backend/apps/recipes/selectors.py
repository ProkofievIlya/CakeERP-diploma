"""Читання: побудова вхідних даних розрахунку з БД і queryset для API."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db.models import Prefetch, QuerySet
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from apps.catalog.models import Ingredient, Price
from apps.core.cache import cached, invalidate
from apps.core.models import User

from .calc import (
    IngredientData,
    LineInput,
    Pricing,
    RecipeCalc,
    RecipeInput,
    calc_recipe,
    change_pct,
    expand_to_ingredients,
    margin_risk,
    monthly_usage,
    net_of_vat,
    pricing,
    purchase_qty,
    q,
    supplier_effect,
    to_basis,
)
from .models import MonthlyOutput, OnecCost, ProductDefect, ProductionFact, Recipe, RecipeLine, RecipeVersion, SalePrice

ZERO = Decimal(0)

ISSUE_TEXT = {
    "price_missing": _l("немає ціни"),
    "unit_conversion_missing": _l("немає перерахунку одиниці в грами"),
    "mass_unknown": _l("невідома маса"),
    "ingredient_missing": _l("сировину не знайдено"),
    "semi_no_cost": _l("у напівфабрикату немає собівартості"),
    "semi_incomplete": _l("у напівфабрикату неповна собівартість"),
    "semi_missing": _l("напівфабрикат не знайдено"),
    "no_lines": _l("порожній склад"),
    "yield_invalid": _l("вихід не задано або ≤ 0"),
    "yield_gt_sum_net": _l("вихід більший за суму нетто"),
    "yield_lt_dry": _l("вихід менший за масу сухих речовин"),
    "manual_cost": _l("собівартість задано вручну (немає рецептури)"),
    "cycle": _l("цикл у складі"),
    "recipe_missing": _l("рецептуру не знайдено"),
    "not_from_1c": _l("є сировина, не зіставлена з 1С"),
    "lab_semi": _l("містить лабораторний НФ"),
}


def issue_text(code: str) -> str:
    """'2:price_missing' → 'рядок 2: немає ціни'; 'cycle:1>2>1' → 'цикл у складі'."""
    line, rest = "", code
    if code[:1].isdigit():
        line, _sep, rest = code.partition(":")
    base = rest.split(":", 1)[0]
    text = str(ISSUE_TEXT.get(base, base))
    return _("рядок {line}: {text}").format(line=line, text=text) if line else text


def lines_input(lines: Iterable[RecipeLine]) -> list[LineInput]:
    return [
        LineInput(
            type=ln.type,
            qty=ln.qty,
            ingredient_id=ln.ingredient_id,
            semi_id=ln.semi_id,
            unit=ln.unit,
            waste_pct=ln.waste_pct,
        )
        for ln in lines
    ]


def version_input(version: RecipeVersion) -> RecipeInput:
    rec = version.recipe
    return RecipeInput(
        id=rec.id,
        name=rec.name,
        yield_g=version.yield_g,
        lines=lines_input(version.lines.all()),
        may_contain=list(rec.may_contain or []),
        manual_cost_per_kg=rec.manual_cost_per_kg,
    )


class DbResolver:
    """Ліниво завантажує сировину/рецептури з кешем на екземпляр; один екземпляр = один узгоджений знімок."""

    def __init__(
        self,
        on_date: date | None = None,
        include_lab: bool = False,
        overrides: dict[int, RecipeInput] | None = None,
    ):
        self.on_date = on_date
        self.include_lab = include_lab
        self.overrides = overrides or {}
        self._ing: dict[int, IngredientData | None] = {}
        self._rec: dict[int, RecipeInput | None] = {}

    def ingredient(self, id: int) -> IngredientData | None:
        if id not in self._ing:
            ing = Ingredient.all_objects.filter(pk=id).first()
            self._ing[id] = None if ing is None else _ingredient_data(ing, ing.price_on(self.on_date))
        return self._ing[id]

    def recipe(self, id: int) -> RecipeInput | None:
        if id in self.overrides:
            return self.overrides[id]
        if id not in self._rec:
            self._rec[id] = self._input(self._recipes([id]).get(id))
        return self._rec[id]

    def preload(self, recipe_ids: Iterable[int]) -> None:
        """Завантажує рецептури з усіма вкладеними НФ і сировиною пачками, до розрахунку.

        Без цього реєстр калькуляцій робив ~13 запитів на кожен виріб (знайдено навантажувальним тестом,
        docs/LOAD-TESTING.md); тепер — кілька запитів на рівень вкладеності НФ і два на всю сировину.
        """
        todo = {i for i in recipe_ids if i not in self._rec and i not in self.overrides}
        ing_ids: set[int] = set()
        while todo:
            found = self._recipes(todo)
            nested: set[int] = set()
            for id in todo:
                inp = self._rec[id] = self._input(found.get(id))
                for ln in inp.lines if inp else []:
                    if ln.semi_id is not None and ln.semi_id not in self._rec and ln.semi_id not in self.overrides:
                        nested.add(ln.semi_id)
                    if ln.ingredient_id is not None:
                        ing_ids.add(ln.ingredient_id)
            todo = nested
        self._preload_ingredients(ing_ids - self._ing.keys())

    def preload_inputs(self, inputs: Iterable[RecipeInput]) -> None:
        """Довантажує НФ і сировину рядків, яких немає в поточних версіях (напр. чернеток поверх затвердженої)."""
        semis: set[int] = set()
        ings: set[int] = set()
        for inp in inputs:
            for ln in inp.lines:
                if ln.semi_id is not None:
                    semis.add(ln.semi_id)
                if ln.ingredient_id is not None:
                    ings.add(ln.ingredient_id)
        self.preload(semis)
        self._preload_ingredients(ings - self._ing.keys())

    def _preload_ingredients(self, ids: set[int]) -> None:
        if not ids:
            return
        prices = Price.objects.filter(ingredient_id__in=ids, unit_check="")  # Ingredient.price_on: unchecked units out
        if self.on_date:
            prices = prices.filter(date__lte=self.on_date)
        latest: dict[int, Decimal] = {}
        # the same rule as Ingredient.price_on: the latest date, then the latest row
        for ing_id, price in prices.order_by("ingredient_id", "-date", "-id").values_list("ingredient_id", "price"):
            latest.setdefault(ing_id, price)
        found = {i.id: i for i in Ingredient.all_objects.filter(pk__in=ids)}
        for id in ids:
            ing = found.get(id)
            self._ing[id] = None if ing is None else _ingredient_data(ing, latest.get(id))

    @staticmethod
    def _recipes(ids: Iterable[int]) -> dict[int, Recipe]:
        qs = Recipe.objects.filter(pk__in=list(ids)).prefetch_related(
            Prefetch("versions__lines", queryset=RecipeLine.objects.order_by("pos", "id"))
        )
        return {r.id: r for r in qs}

    def _input(self, rec: Recipe | None) -> RecipeInput | None:
        if rec is None or (rec.scope == "LAB" and not self.include_lab):
            return None
        v = rec.current_version()
        return RecipeInput(
            id=rec.id,
            name=rec.name,
            yield_g=v.yield_g if v else ZERO,
            lines=lines_input(v.lines.all()) if v else [],
            may_contain=list(rec.may_contain or []),
            manual_cost_per_kg=rec.manual_cost_per_kg,
        )


class _Overlay:
    """Резолвер поверх іншого: для названих рецептур — свій склад (чернетка), решта — зі спільного знімка."""

    def __init__(self, base: DbResolver, overrides: dict[int, RecipeInput]):
        self.base = base
        self.overrides = overrides

    def ingredient(self, id: int) -> IngredientData | None:
        return self.base.ingredient(id)

    def recipe(self, id: int) -> RecipeInput | None:
        return self.overrides[id] if id in self.overrides else self.base.recipe(id)


def _ingredient_data(ing: Ingredient, price: Decimal | None) -> IngredientData:
    nutrition = None
    if ing.protein is not None:
        nutrition = {
            "protein": ing.protein,
            "fat": ing.fat or ZERO,
            "carbs": ing.carbs or ZERO,
            "fiber": ing.fiber or ZERO,
        }
    return IngredientData(
        id=ing.id,
        name=ing.name,
        unit=ing.unit,
        price=price,
        unit_mass_g=ing.grams_per_unit(),
        waste_pct=ing.waste_pct,
        nutrition=nutrition,
        allergens=list(ing.allergens or []),
        allergens_verified=ing.allergens_verified,
        kind=ing.kind,
        solids=(
            {"dry": ing.dry_matter_pct, "sugar": ing.sugar_pct or ZERO, "fat": ing.fat or ZERO}
            if ing.dry_matter_pct is not None
            else None
        ),
        declaration=(
            {"sat_fat": ing.sat_fat, "sugars": ing.sugar_pct or ZERO, "salt": ing.salt}
            if ing.sat_fat is not None and ing.salt is not None
            else None
        ),
    )


def calc_for(
    recipe: Recipe, version: RecipeVersion | None = None, on_date: date | None = None
) -> tuple[RecipeCalc, DbResolver]:
    overrides = {recipe.id: version_input(version)} if version is not None else None
    r = DbResolver(on_date=on_date, include_lab=recipe.scope == "LAB", overrides=overrides)
    return calc_recipe(recipe.id, r), r


def recipes_for(user: User) -> QuerySet[Recipe]:
    """Рецептури, видимі користувачу; версії підвантажено наперед для `current_version()` (без N+1)."""
    qs = Recipe.objects.select_related("category").prefetch_related("versions", "aliases")
    if not user.has_role_perm("view.lab"):
        qs = qs.exclude(scope="LAB")
    return qs


def versions_for(user: User) -> QuerySet[RecipeVersion]:
    qs = RecipeVersion.objects.select_related("recipe", "created_by", "approved_by").prefetch_related(
        "lines__ingredient", "lines__semi"
    )
    if not user.has_role_perm("view.lab"):
        qs = qs.exclude(recipe__scope="LAB")
    return qs


DRAFTS_CACHE = "recipe-drafts"
# signals (apps/recipes/signals.py) reset the cache on every change of the data it is computed from, so it may
# live long; a nightly Celery Beat task computes it again before the working day (warm_drafts_review)
DRAFTS_TTL = 60 * 60 * 6


def _draft_rows() -> list[dict[str, Any]]:
    """Чернетки (остання версія виробничої рецептури — чернетка) з кодами зауважень; без перекладу (кешується)."""
    latest: dict[int, RecipeVersion] = {}
    has_approved: set[int] = set()
    versions = RecipeVersion.objects.filter(recipe__scope="PRODUCTION", recipe__deleted_at__isnull=True).only(
        "id", "recipe_id", "no", "status", "comment", "created_at", "yield_g"
    )
    for v in versions:
        if v.status == "APPROVED":
            has_approved.add(v.recipe_id)
        if v.recipe_id not in latest or v.no > latest[v.recipe_id].no:
            latest[v.recipe_id] = v
    drafts = {rid: v for rid, v in latest.items() if v.status == "DRAFT"}
    if not drafts:
        return []
    names = dict(Recipe.objects.filter(pk__in=list(drafts)).values_list("id", "name"))
    kinds = dict(Recipe.objects.filter(pk__in=list(drafts)).values_list("id", "kind"))
    vids = [v.id for v in drafts.values()]
    not_1c = set(
        RecipeLine.objects.filter(version_id__in=vids, ingredient__external_id="").values_list("version_id", flat=True)
    )
    lab = set(RecipeLine.objects.filter(version_id__in=vids, semi__scope="LAB").values_list("version_id", flat=True))
    r = DbResolver(include_lab=True)
    r.preload(drafts)
    # a draft over an approved version: the approved one stays current for the recipes that use it, the draft is
    # checked on its own; all of them in one snapshot (one by one it was ~150 queries each, a minute on Render)
    over = _draft_inputs({rid: v for rid, v in drafts.items() if rid in has_approved})
    r.preload_inputs(over.values())
    memo: dict[int, RecipeCalc] = {}
    rows = []
    for rid, v in drafts.items():
        if rid in over:
            own = {k: c for k, c in memo.items() if k != rid}  # the shared memo holds the approved version
            c = calc_recipe(rid, _Overlay(r, {rid: over[rid]}), own)
        else:
            c = calc_recipe(rid, r, memo)
        codes = list(c.issues)
        if v.id in not_1c:
            codes.append("not_from_1c")
        if v.id in lab:
            codes.append("lab_semi")
        rows.append(
            {
                "version": v.id,
                "recipe": rid,
                "name": names.get(rid, ""),
                "kind": kinds.get(rid, ""),
                "no": v.no,
                "comment": v.comment,
                "created_at": v.created_at.isoformat() if v.created_at else None,
                "issues": codes,
                "ready": not codes,
            }
        )
    output = output_stats(list(drafts))
    for row in rows:
        stat = output.get(row["recipe"])  # type: ignore[call-overload]
        row["output_month"] = str(stat.qty) if stat else None
        row["output_unit"] = stat.unit if stat else ""
    rows.sort(key=lambda x: str(x["name"]).lower())
    return rows


def _draft_inputs(versions: dict[int, RecipeVersion]) -> dict[int, RecipeInput]:
    """Склад чернеток пачкою: два запити замість двох на кожну версію."""
    if not versions:
        return {}
    recs = {x.id: x for x in Recipe.objects.filter(pk__in=list(versions)).only("id", "name", "may_contain",
                                                                                  "manual_cost_per_kg")}  # fmt: skip
    lines: dict[int, list[RecipeLine]] = {}
    for ln in RecipeLine.objects.filter(version_id__in=[v.id for v in versions.values()]).order_by("pos", "id"):
        lines.setdefault(ln.version_id, []).append(ln)
    return {
        rid: RecipeInput(
            id=rid,
            name=recs[rid].name,
            yield_g=v.yield_g,
            lines=lines_input(lines.get(v.id, [])),
            may_contain=list(recs[rid].may_contain or []),
            manual_cost_per_kg=recs[rid].manual_cost_per_kg,
        )
        for rid, v in versions.items()
        if rid in recs
    }


def draft_review(fresh: bool = False) -> list[dict[str, Any]]:
    """Розбір чернеток рецептур: «готова до затвердження» — без жодного зауваження розрахунку (є всі ціни, вихід
    задано, немає циклів і лабораторних НФ), уся сировина зіставлена з 1С. Розрахунок усіх чернеток — секунди,
    тож результат кешується (DRAFTS_TTL) і скидається сигналами після будь-якої зміни рецептур, сировини чи цін
    (apps/recipes/signals.py), а також після масового затвердження й обміну з 1С."""
    if fresh:
        invalidate(DRAFTS_CACHE)
    return cached(DRAFTS_CACHE, (), DRAFTS_TTL, _draft_rows)


def issue_base(code: str) -> str:
    """Код зауваження без номера рядка й подробиць («2:price_missing» → «price_missing») — для підсумку."""
    rest = code.partition(":")[2] if code[:1].isdigit() else code
    return rest.split(":", 1)[0]


# ---- output from 1C -------------------------------------------------------------------------------------------

OUTPUT_MONTHS = 3


class OutputStat:
    """Середній випуск виробу за місяць (останні OUTPUT_MONTHS місяців з даними 1С)."""

    def __init__(self, qty: Decimal, unit: str, kg: Decimal | None, months: list[date]) -> None:
        self.qty, self.unit, self.kg, self.months = qty, unit, kg, months


def output_window(today: date | None = None) -> list[date]:
    """Місяці для середнього випуску: OUTPUT_MONTHS останніх повних місяців, за які 1С уже надсилала випуск.

    Поточний місяць неповний, тому не береться (якщо даних за минулі місяці немає — береться й він)."""
    today = today or date.today()
    start = today.replace(day=1)
    months = list(MonthlyOutput.objects.filter(month__lt=start).values_list("month", flat=True).distinct())
    if not months:
        months = list(MonthlyOutput.objects.values_list("month", flat=True).distinct())
    return sorted(set(months), reverse=True)[:OUTPUT_MONTHS]


def output_stats(recipe_ids: Iterable[int] | None = None, today: date | None = None) -> dict[int, OutputStat]:
    """Середній місячний випуск за вікном output_window(); вироби без випуску у вікні — відсутні в результаті.

    Середнє — сума за вікно / кількість місяців вікна (місяць без випуску рахується як нуль)."""
    window = output_window(today)
    if not window:
        return {}
    qs = MonthlyOutput.objects.filter(month__in=window).select_related("recipe")
    if recipe_ids is not None:
        qs = qs.filter(recipe_id__in=list(recipe_ids))
    sums: dict[int, tuple[Decimal, str, Decimal | None]] = {}
    for row in qs:
        qty, _unit, kg = sums.get(row.recipe_id, (Decimal(0), row.unit, Decimal(0)))
        row_kg = row.kg
        sums[row.recipe_id] = (qty + row.qty, row.unit, None if kg is None or row_kg is None else kg + row_kg)
    n = Decimal(len(window))
    return {
        rid: OutputStat(
            (qty / n).quantize(Decimal("0.001")),
            unit,
            (kg / n).quantize(Decimal("0.001")) if kg is not None else None,
            window,
        )
        for rid, (qty, unit, kg) in sums.items()
    }


# ---- suppliers: how much of an ingredient the products need and what a supplier change costs ---------------------

USAGE_CACHE = "supplier-usage"
USAGE_TTL = 300
INACTIVE = ("DISCONTINUED", "ARCHIVED")


def _product_outputs(today: date | None = None) -> dict[int, Decimal]:
    """Середній випуск виробів за місяць, кг (лише вироби виробництва; НФ не рахуються, щоб не подвоїти)."""
    stats = output_stats(today=today)
    products = set(
        Recipe.objects.filter(pk__in=list(stats), kind="PRODUCT", scope="PRODUCTION").values_list("pk", flat=True)
    )
    return {rid: s.kg for rid, s in stats.items() if rid in products and s.kg}


def ingredient_usage(today: date | None = None) -> dict[int, Decimal]:
    """Потреба кожної сировини за місяць в одиницях закупівлі (calc.monthly_usage) за випуском 1С; кеш 5 хв."""

    def compute() -> dict[int, Decimal]:
        outputs = _product_outputs(today)
        r = DbResolver(on_date=today)
        r.preload(outputs)
        return monthly_usage(outputs, r)

    return cached(USAGE_CACHE, ("usage", today), USAGE_TTL, compute)


def _containing(ingredient_id: int) -> set[int]:
    """Рецептури, версії яких містять сировину прямо або через НФ будь-якої вкладеності (кілька запитів)."""
    ids = set(RecipeLine.objects.filter(ingredient_id=ingredient_id).values_list("version__recipe_id", flat=True))
    frontier = set(ids)
    while frontier:
        parents = set(RecipeLine.objects.filter(semi_id__in=frontier).values_list("version__recipe_id", flat=True))
        frontier = parents - ids
        ids |= frontier
    return ids


def supplier_impact(
    ingredient: Ingredient, suppliers: list[tuple[str, Decimal | None]], today: date | None = None
) -> dict[str, Any]:
    """Що буде із собівартістю виробів, якщо купувати сировину в іншого постачальника (docs/calc-rules.md §23).

    Вироби — чинні вироби виробництва, у складі яких є сировина (НФ розкладено). Для кожного: кількість на 1 кг,
    собівартість 1 кг, середній випуск з 1С і зміна за цінами кожного постачальника — на 1 кг і за місяць.
    `suppliers` — пари (постачальник, його остання ціна).
    """
    r = DbResolver(on_date=today)
    candidates = Recipe.objects.filter(
        pk__in=list(_containing(ingredient.pk)), kind="PRODUCT", scope="PRODUCTION"
    ).exclude(status__in=INACTIVE)
    ids = list(candidates.values_list("pk", flat=True))
    r.preload(ids)
    data = r.ingredient(ingredient.pk)
    current = data.price if data else None
    stats = output_stats(ids, today)
    products: list[dict[str, Any]] = []
    totals: dict[str, Decimal | None] = {name: ZERO for name, _price in suppliers}
    usage = ZERO
    for rid in ids:
        rec = r.recipe(rid)
        if rec is None or rec.yield_g <= 0 or data is None:
            continue
        need = expand_to_ingredients(rid, r, Decimal(1000) / rec.yield_g).get(ingredient.pk)
        if need is None:
            continue
        qty = purchase_qty(need, data)
        stat = stats.get(rid)
        kg = stat.kg if stat else None
        cost = calc_recipe(rid, r).cost_per_kg
        effects = []
        for name, price in suppliers:
            per_kg = supplier_effect(qty, current, price)
            month = per_kg * kg if per_kg is not None and kg is not None else None
            total = totals[name]
            if per_kg is None:
                totals[name] = None
            elif month is not None and total is not None:
                totals[name] = total + month
            effects.append({
                "supplier": name,
                "per_kg": per_kg,
                "pct": per_kg * 100 / cost if per_kg is not None and cost else None,
                "month": month,
            })  # fmt: skip
        if kg is not None:
            usage += qty * kg
        products.append(
            {"id": rid, "name": rec.name, "qty": qty, "cost_per_kg": cost, "kg_month": kg, "effects": effects}
        )
    products.sort(key=lambda p: (p["kg_month"] is None, -(p["kg_month"] or ZERO), p["name"]))
    return {
        "current_price": current,
        "usage_month": usage,
        "totals": [{"supplier": name, "price": price, "diff_pct": change_pct(current, price), "month": totals[name]}
                   for name, price in suppliers],
        "products": products,
    }  # fmt: skip


# ---- sale prices from 1C and margin risk (docs/calc-rules.md §28–§29) --------------------------------------------

MARGIN_CACHE = "margin-risk"
MARGIN_TTL = 300


def latest_sale_prices(recipe_ids: list[int]) -> dict[int, dict[str, SalePrice]]:
    """Остання ціна продажу кожного типу для виробів (один запит)."""
    out: dict[int, dict[str, SalePrice]] = {}
    for sp in SalePrice.objects.filter(recipe_id__in=recipe_ids).order_by("recipe_id", "price_type", "-date", "-id"):
        out.setdefault(sp.recipe_id, {}).setdefault(sp.price_type, sp)
    return out


def margin_risk_rows(raise_pct: Decimal, include_pack: bool, price_type: str = "") -> list[dict[str, Any]]:
    """Маржа чинних виробів виробництва з ціною продажу і що з нею буде при подорожчанні сировини (calc §29).

    Порядок: збиткові зараз, далі ті, що стануть збитковими, далі за запасом до збитку. Розрахунок усіх виробів
    важкий, тому результат кешується на MARGIN_TTL с (обмін з цінами скидає кеш)."""

    def compute() -> list[dict[str, Any]]:
        qs = Recipe.objects.filter(scope="PRODUCTION", kind="PRODUCT").exclude(status__in=INACTIVE)
        recipes = list(qs)
        typed = latest_sale_prices([rec.pk for rec in recipes]) if price_type else {}
        if price_type:
            recipes = [rec for rec in recipes if price_type in typed.get(rec.pk, {})]
        else:
            recipes = [rec for rec in recipes if rec.actual_price]
        outputs = output_stats([rec.pk for rec in recipes])
        vat = Decimal(settings.ONEC_VAT_PCT)
        r = DbResolver()
        r.preload(rec.pk for rec in recipes)
        memo: dict[int, RecipeCalc] = {}
        rows: list[dict[str, Any]] = []
        for rec in recipes:
            c = calc_recipe(rec.pk, r, memo)
            sp = typed[rec.pk][price_type] if price_type else None
            p = pricing(
                c,
                overhead_pct=rec.overhead_pct or Decimal(0),
                markup_pct=rec.markup_pct or Decimal(0),
                piece_mass_g=rec.piece_mass_g,
                pcs_per_batch=rec.pcs_per_batch,
                actual_price=net_of_vat(sp.price, sp.vat_included, vat) if sp else rec.actual_price,
                price_unit=sp.unit if sp else rec.actual_price_unit,
            )
            out = outputs.get(rec.pk)
            monthly = to_basis(out.qty, out.unit, p.basis, rec.piece_mass_g, per_unit=False) if out else None
            m = margin_risk(p, raise_pct, include_pack=include_pack, monthly_qty=monthly)
            rows.append(
                {
                    "id": rec.pk,
                    "name": rec.name,
                    "basis": p.basis,
                    "complete": c.complete,
                    "price_type": sp.price_type if sp else rec.actual_price_type,
                    "price": q(p.actual_price, 2),
                    "full_cost": q(p.full_cost, 2),
                    "margin_amount": q(m.margin_amount, 2),
                    "margin_pct": q(m.margin_pct, 2),
                    "extra_cost": q(m.extra_cost, 2),
                    "margin_after": q(m.margin_after, 2),
                    "margin_after_pct": q(m.margin_after_pct, 2),
                    "breakeven_pct": q(m.breakeven_pct, 1),
                    "level": m.level,
                    "monthly_qty": q(monthly, 1),
                    "monthly_margin": q(m.monthly_margin, 0),
                    "monthly_extra_cost": q(m.monthly_extra_cost, 0),
                }
            )
        order = {"LOSS": 0, "RISK": 1, "OK": 2, "UNKNOWN": 3}

        def rank(x: dict[str, Any]) -> tuple[int, Decimal, str]:
            return order[str(x["level"])], Decimal(str(x["breakeven_pct"] or "1e9")), str(x["name"])

        return sorted(rows, key=rank)

    return cached(MARGIN_CACHE, (str(raise_pct), include_pack, price_type), MARGIN_TTL, compute)


# ---- production data of 1C on the recipe card: norm vs fact, defects, the cost of 1C ---------------------------

FACT_MONTHS = 6
DEVIATION_PCT = Decimal(5)  # a component used this much above or below its norm is highlighted


def onec_production(recipe: Recipe, p: Pricing | None) -> dict[str, Any]:
    """Що 1С знає про виробництво виробу: норма й факт витрат за місяцями, брак з причинами й собівартість 1С
    поруч із плановою собівартістю програми (`p` — None, якщо роль не бачить цін)."""
    facts = list(ProductionFact.objects.filter(recipe=recipe).order_by("-month", "item_name"))
    months = sorted({f.month for f in facts}, reverse=True)[:FACT_MONTHS]
    by_month = []
    for m in months:
        lines = []
        for f in (x for x in facts if x.month == m):
            dev = change_pct(f.norm_qty, f.qty) if f.norm_qty else None
            lines.append({
                "item_name": f.item_name, "ingredient": f.ingredient_id, "semi": f.semi_id, "unit": f.unit,
                "qty": q(f.qty, 3), "norm_qty": q(f.norm_qty, 3), "deviation_pct": q(dev, 1),
                "waste_qty": q(f.waste_qty, 3), "defect_qty": q(f.defect_qty, 3),
                "flag": dev is not None and abs(dev) >= DEVIATION_PCT,
            })  # fmt: skip
        by_month.append({"month": m, "lines": lines})
    defects = [
        {"month": d.month, "origin": d.source, "reason": d.reason, "qty": q(d.qty, 3), "output_qty": q(d.output_qty, 3)}
        for d in ProductDefect.objects.filter(recipe=recipe).order_by("-month", "source", "-qty")[:60]
    ]
    costs = []
    for c in OnecCost.objects.filter(recipe=recipe).order_by("-month")[:12]:
        planned = None
        if p is not None and p.full_cost is not None and c.unit in ("pcs", "kg"):
            planned = to_basis(p.full_cost, p.basis, c.unit, recipe.piece_mass_g, per_unit=True)
        money = (lambda v: q(v, 2)) if p is not None else (lambda v: None)
        costs.append({
            "month": c.month, "unit": c.unit, "qty": q(c.qty, 3), "unit_cost": money(c.unit_cost),
            "materials": money(c.materials), "labour": money(c.labour), "energy": money(c.energy),
            "variable": money(c.variable), "fixed": money(c.fixed), "planned_full_cost": money(planned),
            "planned_diff_pct": q(change_pct(planned, c.unit_cost), 1) if p is not None else None,
        })  # fmt: skip
    return {"facts": by_month, "defects": defects, "costs": costs}
