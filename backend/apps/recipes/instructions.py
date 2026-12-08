"""Технологічна інструкція (пункт ТЗ 9) і робоча рецептура для лінії (пункт 8).

ТІ складається з розділів. Технолог пише текст розділу сам; порожній розділ програма заповнює з рецептури
(процес — з чинних версій виробу й усіх його НФ у порядку приготування, якість — з техкарти: органолептика,
фізико-хімічні норми з допусками, харчова цінність, мікробіологія; зберігання — з рецептури,
сировина — склад-компоненти).
У PDF розділ процесу починається з рецептури «сировина × НФ» (calc.tech_matrix), як у техкарті.
Робоча рецептура — масштаб на заміс без цін: виріб і кожен НФ окремим розділом (calc.production_plan).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.catalog.models import Ingredient
from apps.core.audit import log
from apps.core.models import User

from . import techcard
from .calc import THOUSAND, RecipeCalc, label_composition, production_plan, q
from .models import INSTRUCTION_SECTIONS, Recipe, TechInstruction
from .selectors import DbResolver, calc_for


def _process(recipe: Recipe, r: DbResolver) -> str:
    """Процес усіх НФ (спершу ті, що готуються раніше) і виробу — з описів процесу в чинних версіях."""
    plan = production_plan(recipe.id, r, Decimal(1))
    ids = [sec.recipe_id for sec in plan]
    found = Recipe.all_objects.in_bulk(ids)
    if len(plan) == 1:  # no semi-finished products: just the product's own process
        v = recipe.current_version()
        return (v.process if v else "").strip()
    parts = []
    for sec in reversed(plan):  # the plan lists the product first; on the line semi-finished products come first
        rec = found.get(sec.recipe_id)
        v = rec.current_version() if rec else None
        text = (v.process if v else "").strip() or "опис процесу не заповнено в рецептурі"
        title = "Виріб" if sec.recipe_id == recipe.id else "Напівфабрикат"
        parts.append(f"{title} «{sec.name}»:\n{text}")
    return "\n\n".join(parts)


def _quality(recipe: Recipe, c: RecipeCalc) -> str:
    """Показники якості з техкарти: органолептика, фізико-хімічні норми виробу з допусками, харчова цінність."""
    d = techcard.data(recipe)
    lines = [f"{x['title']}: {x['value']}." for x in d["organoleptic"] if x["value"]]
    final = techcard.FINAL
    for row in [*d["physchem"]["rows"], *d["physchem"]["extra"]]:
        value = row["values"].get(final)
        if value:
            tol = f" ({row['tolerance']})" if row.get("tolerance") else ""
            lines.append(f"{row['title']}{tol}: {value}.")
    e = d["energy"]
    lines.append(
        f"Харчова цінність на 100 г: білки {e['protein']} г, жири {e['fat']} г, вуглеводи {e['carbs']} г; "
        f"енергетична цінність {e['kcal']} ккал / {e['kj']} кДж."
    )
    micro = [f"{x['title']}: {x['value']}" for x in d["micro"] if x["value"]]
    if micro:
        lines.append("Мікробіологічні показники — " + "; ".join(micro) + ".")
    return "\n".join(lines)


def _defaults(recipe: Recipe, c: RecipeCalc, r: DbResolver) -> dict[str, str]:
    ings = Ingredient.all_objects.in_bulk([i for i, _g in label_composition(recipe.id, r)])
    raw = [f"{ing.name}" + (f" — {ing.composition}" if ing.composition else "") for ing in ings.values()]
    storage = recipe.storage or ""
    if recipe.shelf_life_hours:
        storage = f"{storage}. Термін придатності {recipe.shelf_life_hours} год.".strip(". ") + "."
    return {
        "scope": f"Інструкція поширюється на виріб «{recipe.name}» і визначає технологію його виготовлення.",
        "raw": "Сировина має відповідати чинним нормативним документам і супровідним документам постачальника:\n"
        + "\n".join(raw),
        "process": _process(recipe, r),
        "quality": _quality(recipe, c),
        "packaging": "Пакування й маркування — згідно з етикеткою виробу.",
        "storage": storage,
        "control": "Контроль — за точками, визначеними планом HACCP підприємства.",
        "safety": "",
    }


def instruction(recipe: Recipe) -> dict[str, Any]:
    """Розділи ТІ: збережений текст технолога або заповнений з рецептури (`auto` — які саме автоматичні)."""
    saved = TechInstruction.objects.filter(recipe=recipe).first()
    c, r = calc_for(recipe)
    defaults = _defaults(recipe, c, r)
    stored = saved.sections if saved else {}
    sections = []
    for key, title in INSTRUCTION_SECTIONS.items():
        text = (stored.get(key) or "").strip()
        sections.append({"key": key, "title": str(title), "text": text or defaults[key], "auto": not text})
    return {"recipe": recipe.pk, "number": saved.number if saved else "", "sections": sections}


@transaction.atomic
def save_instruction(recipe: Recipe, number: str, sections: dict[str, str], user: User) -> TechInstruction:
    """Зберігає лише розділи, які технолог змінив (решта лишається автоматичною)."""
    clean = {k: v.strip() for k, v in sections.items() if k in INSTRUCTION_SECTIONS and v and v.strip()}
    ti, _created = TechInstruction.all_objects.update_or_create(
        recipe=recipe, defaults={"number": number[:64], "sections": clean, "updated_by": user, "deleted_at": None}
    )
    log(user, ti, "update", after={"sections": sorted(clean)})
    return ti


def line_recipe(recipe: Recipe, target_g: Decimal) -> list[dict[str, Any]]:
    """Робоча рецептура на заміс `target_g`: розділи виробу й НФ з кількостями в кг і шт, без цін."""
    _c, r = calc_for(recipe)
    return [
        {
            "recipe": sec.recipe_id,
            "name": sec.name,
            "need_kg": q(sec.need_g / THOUSAND, 3),
            "k": q(sec.k, 4),
            "lines": [
                {
                    "type": ln.type,
                    "ref": ln.ref_id,
                    "name": ln.name,
                    "qty": q(ln.qty / THOUSAND, 3) if ln.unit == "g" else q(ln.qty, 2),
                    "unit": "kg" if ln.unit == "g" else "pcs",
                }
                for ln in sec.lines
            ],
        }
        for sec in production_plan(recipe.id, r, target_g)
    ]
