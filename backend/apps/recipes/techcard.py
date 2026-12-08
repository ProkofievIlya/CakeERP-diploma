"""Технологічна карта за зразком технолога (аркуш «тех карта» робочого файлу, пункт ТЗ 2).

Зразок: «Затверджую», «Рецептура № …», таблиця «сировина × напівфабрикати» з кількістю в натурі й у сухих
речовинах, жиром і цукром, рядки «Разом» і «Вихід готового виробу», частки жиру й цукру на СР; далі розділи
1. Характеристика виробу (органолептика), 2. Фізико-хімічні показники (норми з допусками для НФ і готового
виробу), 3. Мікробіологічні показники, 4. Токсичні елементи, 5. Мікотоксини й пестициди, 6. Енергетична цінність.

Розрахунки — calc.tech_matrix і calc.solids_summary; тут — дані технолога (модель TechCard) і типові значення.
Порожнє поле технолога = розраховане або типове значення.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.core.audit import log
from apps.core.models import User

from .calc import RecipeCalc, TechMatrix, calc_recipe, solids_summary, tech_matrix
from .models import Recipe, RecipeVersion, TechCard
from .selectors import calc_for

# stored in documents: always in the main language
ORGANOLEPTIC = {
    "shape": "Форма",
    "surface": "Поверхня",
    "color": "Колір",
    "taste": "Смак",
    "smell": "Запах",
}
ORGANOLEPTIC_DEFAULTS = {"taste": "відповідає вхідним інгредієнтам", "smell": "відповідає вхідним інгредієнтам"}
PHYSCHEM = {
    "moisture": "Масова частка вологи, %",
    "sugar": "Масова частка цукру (за сахарозою) в перерахунку на сухі речовини, %",
    "fat": "Масова частка жиру в перерахунку на сухі речовини, %",
}
DEFAULT_TOLERANCE = "±3"
MICRO = {
    "group": "Група продуктів",
    "kmafanm": "КМАФАнМ, КУО в 1 г, не більше ніж",
    "bgkp": "БГКП (коліформи): маса продукту, г, у якій не допускаються",
    "s_aureus": "S. aureus: маса продукту, г, у якій не допускаються",
    "yeast": "Дріжджі, КУО в 1 г, не більше ніж",
    "mould": "Плісеневі гриби, КУО в 1 г, не більше ніж",
}
DEFAULT_TOXIC = [
    {"name": "Свинець", "level": "0,5", "method": "згідно з ГОСТ 26932, ГОСТ 30178"},
    {"name": "Кадмій", "level": "0,1", "method": "згідно з ГОСТ 26933, ГОСТ 30178"},
    {"name": "Миш'як", "level": "0,3", "method": "згідно з ГОСТ 26930"},
    {"name": "Ртуть", "level": "0,02", "method": "згідно з ГОСТ 26927"},
]
DEFAULT_MYCOTOXINS = (
    "Афлатоксин B1 — 0,005 згідно з МР 2273, МУ 4082; дезоксиніваленол — 0,7 згідно з МР 2273, МУ 4082; "
    "пестициди: ГХЦГ (α-, β-, γ-ізомери) — 0,2, ДДТ та його метаболіти — 0,02 згідно з ДСанПіН 8.8.1.2.3.4-000 "
    "(регламентувати в сировині)."
)
FINAL = "final"


def num(x: Decimal | None, places: int = 1) -> str:
    """Число для документа: кома як десятковий роздільник, «—» якщо невідоме."""
    if x is None:
        return "—"
    return format(x.quantize(Decimal(1).scaleb(-places)), "f").replace(".", ",")


def _physchem_auto(c: RecipeCalc) -> dict[str, str]:
    if not c.solids_complete:
        return {k: "" for k in PHYSCHEM}
    s = solids_summary(c.solids100)
    if s.moisture_pct < 0:  # more dry matter than product: the yield is too small, nothing to print
        return {k: "" for k in PHYSCHEM}
    return {"moisture": num(s.moisture_pct), "sugar": num(s.sugar_on_dry_pct), "fat": num(s.fat_on_dry_pct)}


def matrix_json(m: TechMatrix) -> dict[str, Any]:
    """Таблиця «сировина × НФ» для API: кг з 4 знаками (як у зразку технолога), відсотки з 1 знаком."""

    def kg(g: Decimal | None) -> str | None:
        return None if g is None else format((g / 1000).quantize(Decimal("0.0001")), "f")

    def p(x: Decimal | None) -> str | None:
        return None if x is None else format(x.quantize(Decimal("0.01")), "f")

    return {
        "columns": [{"title": col.title, "semi": col.semi_id, "output_kg": kg(col.output_g)} for col in m.columns],
        "rows": [
            {
                "ingredient": row.ingredient_id,
                "name": row.name,
                "dry_pct": p(row.dry_pct),
                "by_column_kg": [kg(v) for v in row.by_column],
                "total_kg": kg(row.total_g),
                "dry_kg": kg(row.dry_g),
                "fat_pct": p(row.fat_pct),
                "fat_kg": kg(row.fat_g),
                "sugar_pct": p(row.sugar_pct),
                "sugar_kg": kg(row.sugar_g),
            }
            for row in m.rows
        ],
        "column_totals_kg": [kg(v) for v in m.column_totals],
        "total_kg": kg(m.total_g),
        "dry_kg": kg(m.dry_g),
        "fat_kg": kg(m.fat_g),
        "sugar_kg": kg(m.sugar_g),
        "yield_kg": kg(m.yield_g),
        "fat_on_dry_pct": p(m.fat_on_dry_pct),
        "sugar_on_dry_pct": p(m.sugar_on_dry_pct),
    }


def data(recipe: Recipe, version: RecipeVersion | None = None) -> dict[str, Any]:
    """Дані техкарти: збережене технологом поверх розрахованого й типового (`auto` — значення не змінювали)."""
    saved = TechCard.objects.filter(recipe=recipe).first()
    c, r = calc_for(recipe, version)
    m = tech_matrix(recipe.id, r)
    org = (saved.organoleptic if saved else {}) or {}
    phys = (saved.physchem if saved else {}) or {}
    micro = (saved.micro if saved else {}) or {}
    columns = [{"key": str(col.semi_id), "title": col.title} for col in m.columns if col.semi_id]
    columns.append({"key": FINAL, "title": "Готовий виріб"})
    memo: dict[int, RecipeCalc] = {}
    auto = {col["key"]: _physchem_auto(calc_recipe(int(col["key"]), r, memo)) for col in columns[:-1]}
    auto[FINAL] = _physchem_auto(c)
    stored_values: dict[str, dict[str, str]] = phys.get("values") or {}
    tolerance: dict[str, str] = phys.get("tolerance") or {}
    rows = []
    for key, title in PHYSCHEM.items():
        own = stored_values.get(key) or {}
        rows.append(
            {
                "key": key,
                "title": title,
                "tolerance": tolerance.get(key) or DEFAULT_TOLERANCE,
                "values": {col["key"]: own.get(col["key"]) or auto[col["key"]][key] for col in columns},
                "computed": {col["key"]: auto[col["key"]][key] for col in columns},
            }
        )
    extra = [
        {"title": str(x.get("title", "")), "tolerance": str(x.get("tolerance", "")), "values": x.get("values") or {}}
        for x in phys.get("extra") or []
        if x.get("title")
    ]
    n = c.nutrition100
    return {
        "recipe": recipe.pk,
        "number": (saved.number if saved else "") or recipe.code,
        "organoleptic": [
            {"key": k, "title": t, "value": org.get(k) or ORGANOLEPTIC_DEFAULTS.get(k, ""), "auto": not org.get(k)}
            for k, t in ORGANOLEPTIC.items()
        ],
        "physchem": {"columns": columns, "rows": rows, "extra": extra},
        "micro": [{"key": k, "title": t, "value": str(micro.get(k) or "")} for k, t in MICRO.items()],
        "toxic": (saved.toxic if saved and saved.toxic else DEFAULT_TOXIC),
        "mycotoxins": (saved.mycotoxins if saved and saved.mycotoxins else DEFAULT_MYCOTOXINS),
        "energy": {
            "protein": num(n["protein"]),
            "fat": num(n["fat"]),
            "carbs": num(n["carbs"]),
            "kcal": num(n["kcal"], 0),
            "kj": num(n["kj"], 0),
            "complete": c.nutrition_complete,
        },
        "matrix": matrix_json(m),
    }


def _clean(d: Any, keys: dict[str, str]) -> dict[str, str]:
    if not isinstance(d, dict):
        return {}
    return {k: str(v).strip()[:500] for k, v in d.items() if k in keys and v is not None and str(v).strip()}


@transaction.atomic
def save(recipe: Recipe, payload: dict[str, Any], user: User) -> TechCard:
    """Зберігає дані технолога; порожні значення не зберігаються (лишається розраховане або типове)."""
    phys = payload.get("physchem") or {}
    values = {
        key: {str(col): str(v).strip()[:64] for col, v in (cols or {}).items() if v is not None and str(v).strip()}
        for key, cols in (phys.get("values") or {}).items()
        if key in PHYSCHEM
    }
    extra = [
        {
            "title": str(x.get("title", "")).strip()[:255],
            "tolerance": str(x.get("tolerance", "")).strip()[:32],
            "values": {str(k): str(v).strip()[:64] for k, v in (x.get("values") or {}).items() if v},
        }
        for x in phys.get("extra") or []
        if isinstance(x, dict) and str(x.get("title", "")).strip()
    ]
    toxic = [
        {k: str(x.get(k, "")).strip()[:255] for k in ("name", "level", "method")}
        for x in payload.get("toxic") or []
        if isinstance(x, dict) and str(x.get("name", "")).strip()
    ]
    tc, _created = TechCard.all_objects.update_or_create(
        recipe=recipe,
        defaults={
            "number": str(payload.get("number") or "").strip()[:64],
            "organoleptic": _clean(payload.get("organoleptic"), ORGANOLEPTIC),
            "physchem": {
                "tolerance": _clean(phys.get("tolerance"), PHYSCHEM),
                "values": {k: v for k, v in values.items() if v},
                "extra": extra,
            },
            "micro": _clean(payload.get("micro"), MICRO),
            "toxic": toxic if toxic != DEFAULT_TOXIC else [],
            "mycotoxins": str(payload.get("mycotoxins") or "").strip()
            if str(payload.get("mycotoxins") or "").strip() != DEFAULT_MYCOTOXINS
            else "",
            "updated_by": user,
            "deleted_at": None,
        },
    )
    log(user, tc, "update", after={"number": tc.number})
    return tc
