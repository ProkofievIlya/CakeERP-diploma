"""Документи технолога в Excel: ті самі дані, що й у друкованих PDF (pdf.py), але таблицями для розрахунків.

Калькуляційна карта, калькуляція «на підпис», техкарта, робоча рецептура й технологічна інструкція. Офіційні
документи — державною мовою (українською) незалежно від мови інтерфейсу, як і PDF. Розрахунок — лише calc.py.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from apps.catalog.domain import ALLERGENS
from apps.core.export import Col, Meta, Report, Section

from .calc import THOUSAND, Pricing, RecipeCalc, SignoffCard, SignoffLine, TechMatrix
from .pdf import SIGNOFF_PREFIX, TYPES, UNITS, Header

UA = "uk"


def _kg(g: Decimal | None) -> Decimal | None:
    return None if g is None else g / THOUSAND


def _meta(h: Header) -> Meta:
    out: Meta = [("Рецептура", h.recipe)]
    if h.code:
        out.append(("№ рецептури", h.code))
    out += [("Версія", h.version), ("Вихід партії, кг", f"{h.yield_g / THOUSAND:.3f}".replace(".", ","))]
    if h.piece_mass_g:
        out.append(("Маса 1 шт, г", f"{h.piece_mass_g:.0f}"))
    out.append(("Сформовано", f"{h.on_date:%d.%m.%Y}"))
    return out


def _issues(complete: bool, texts: list[str]) -> list[Any]:
    return [] if complete else ["Увага: розрахунок неповний. " + "; ".join(texts[:8])]


def costing_card(h: Header, c: RecipeCalc, p: Pricing, issue_texts: list[str], filename: str) -> Report:
    """Калькуляційна карта: склад партії з нормами, цінами й сумами; підсумок на 1 кг або 1 шт."""
    rows = []
    for ln in c.lines:
        kg = ln.unit == "g"
        rows.append(
            {
                "no": ln.index + 1,
                "name": ln.name or "—",
                "type": TYPES.get(ln.type, ln.type),
                "unit": "кг" if kg else UNITS.get(ln.unit, ln.unit),
                "qty": ln.qty / THOUSAND if kg else ln.qty,
                "price": ln.unit_cost * THOUSAND if ln.unit_cost is not None and kg else ln.unit_cost,
                "cost": ln.cost,
            }
        )
    rows += [
        {"name": "Сировина й напівфабрикати", "cost": c.material_cost},
        {"name": "Упаковка", "cost": c.packaging_cost},
    ]
    basis = "1 шт" if p.basis == "pcs" else "1 кг"
    summary = [
        ("Сировина", p.material),
        ("Накладні витрати", p.overhead),
        ("Упаковка", p.packaging),
        ("Повна собівартість", p.full_cost),
        ("Рекомендована ціна (з націнкою)", p.recommended_price),
        ("Фактична ціна продажу", p.actual_price),
        ("Маржа, %", p.margin_pct),
    ]
    return Report(
        title="Калькуляційна карта",
        filename=filename,
        meta=_meta(h),
        language=UA,
        sections=[
            Section(
                cols=[
                    Col("no", "№", "int", 5),
                    Col("name", "Найменування", width=40),
                    Col("type", "Тип", width=14),
                    Col("unit", "Од.", width=6),
                    Col("qty", "Норма на партію", "num", 13),
                    Col("price", "Ціна за од., грн", "money", 13),
                    Col("cost", "Сума, грн", "money", 12),
                ],
                rows=rows,
                warn=lambda r: "no" in r and r.get("price") is None,
            ),
            Section(
                title=f"Підсумок на {basis}",
                cols=[Col("k", "Показник", width=40), Col("v", "грн", "money", 13)],
                rows=[{"k": k, "v": v} for k, v in summary],
            ),
        ],
        notes=_issues(c.complete, issue_texts),
    )


def _matrix(m: TechMatrix) -> Section:
    """Рецептура «сировина × НФ», кг на партію, як у техкарті технолога."""
    cols = [Col("no", "№", "int", 5), Col("name", "Найменування сировини", width=34), Col("dry", "СР, %", "num", 8)]
    cols += [Col(f"c{i}", col.title, "num", 11) for i, col in enumerate(m.columns)]
    cols += [
        Col("total", "У натурі", "num", 10),
        Col("dry_kg", "У сухих", "num", 10),
        Col("fat", "Жир, %", "num", 8),
        Col("fat_kg", "Жир, факт", "num", 9),
        Col("sugar", "Цукор, %", "num", 8),
        Col("sugar_kg", "Цукор, факт", "num", 9),
    ]
    rows: list[dict[str, Any]] = []
    for i, r in enumerate(m.rows, 1):
        row: dict[str, Any] = {
            "no": i,
            "name": r.name,
            "dry": r.dry_pct,
            "total": _kg(r.total_g),
            "dry_kg": _kg(r.dry_g),
            "fat": r.fat_pct,
            "fat_kg": _kg(r.fat_g),
            "sugar": r.sugar_pct,
            "sugar_kg": _kg(r.sugar_g),
        }
        row.update({f"c{j}": _kg(v) or None for j, v in enumerate(r.by_column)})
        rows.append(row)
    total: dict[str, Any] = {"name": "Разом", "total": _kg(m.total_g), "dry_kg": _kg(m.dry_g)}
    total.update({"fat_kg": _kg(m.fat_g), "sugar_kg": _kg(m.sugar_g)})
    total.update({f"c{j}": _kg(v) for j, v in enumerate(m.column_totals)})
    out: dict[str, Any] = {"name": "Вихід готового виробу", "total": _kg(m.yield_g)}
    out.update({f"c{j}": _kg(col.output_g) for j, col in enumerate(m.columns)})
    ratio = {"name": f"Х жиру на СР = {_pct(m.fat_on_dry_pct)} %; Х цукру на СР = {_pct(m.sugar_on_dry_pct)} %"}
    return Section(
        title="Рецептура (кг на партію; нетто в момент закладки)", cols=cols, rows=[*rows, total, out, ratio]
    )


def _value_of(key: str) -> Callable[[Mapping[str, Any]], Any]:
    """Значення фізико-хімічного показника для колонки `key` (виріб або НФ)."""
    return lambda row: (row.get("values") or {}).get(key)


def _pct(x: Decimal | None) -> str:
    return "—" if x is None else f"{x:.2f}".replace(".", ",")


def tech_card(
    h: Header,
    d: dict[str, Any],
    m: TechMatrix,
    c: RecipeCalc,
    packs: list[tuple[str, str]],
    storage: str,
    shelf_life_hours: int | None,
    issue_texts: list[str],
    filename: str,
) -> Report:
    """Технологічна карта: рецептура «сировина × НФ», пакування й розділи 1–6, алергени, умови зберігання."""
    meta = _meta(h)
    if d.get("number"):
        meta.insert(1, ("Рецептура №", d["number"]))
    kv = [Col("k", "Назва показника", width=34), Col("v", "Характеристика", width=60)]
    pc = d["physchem"]
    phys_cols = [Col("title", "Показник", width=34), Col("tolerance", "Допуск", width=10)]
    phys_cols += [Col(_value_of(col["key"]), col["title"], width=14) for col in pc["columns"]]
    e = d["energy"]
    allergens = ", ".join(str(ALLERGENS.get(a, a)) for a in c.allergens) or "немає"
    if c.allergens_unverified:
        allergens += ". Алергени не підтверджено технологом для сировини: " + ", ".join(c.allergens_unverified)
    may = ", ".join(str(ALLERGENS.get(a, a)) for a in c.may_contain)
    keep = storage or "—"
    if shelf_life_hours:
        keep += f"; термін придатності {shelf_life_hours} год"
    sections = [_matrix(m)]
    if packs:
        sections.append(
            Section(
                title="Пакування",
                cols=[Col("k", "Найменування", width=40), Col("v", "Кількість", width=12)],
                rows=[{"k": a, "v": b} for a, b in packs],
            )
        )
    sections += [
        Section(
            title=f"1. Характеристика виробу: {h.recipe}",
            cols=kv,
            rows=[{"k": x["title"], "v": x["value"] or "—"} for x in d["organoleptic"]],
        ),
        Section(title="2. Фізико-хімічні показники якості", cols=phys_cols, rows=[*pc["rows"], *pc["extra"]]),
        Section(
            title="3. Мікробіологічні показники",
            cols=[Col("k", "Показник", width=40), Col("v", "Норма", width=30)],
            rows=[{"k": x["title"], "v": x["value"] or "—"} for x in d["micro"]],
        ),
        Section(
            title="4. Вміст токсичних елементів",
            cols=[
                Col("name", "Назва токсичного елемента", width=26),
                Col("level", "Допустимий рівень, мг/кг, не більше ніж", width=22),
                Col("method", "Метод контролю", width=36),
            ],
            rows=d["toxic"],
        ),
        Section(
            title="5. Вміст мікотоксинів і пестицидів, мг/кг, не більше ніж",
            cols=[Col("v", "Значення", width=80)],
            rows=[{"v": d["mycotoxins"] or "—"}],
        ),
        Section(
            title="6. Енергетична цінність у 100 г продукту",
            cols=[
                Col("protein", "Білки, г", "num", 10),
                Col("fat", "Жири, г", "num", 10),
                Col("carbs", "Вуглеводи, г", "num", 12),
                Col("kcal", "ккал", "num", 10),
                Col("kj", "кДж", "num", 10),
            ],
            rows=[e],
        ),
        Section(
            title="Алергени й зберігання",
            cols=kv,
            rows=[
                {"k": "Алергени", "v": allergens},
                {"k": "Може містити", "v": may or "—"},
                {"k": "Умови зберігання", "v": keep},
            ],
        ),
    ]
    notes = _issues(c.complete, issue_texts)
    if not e["complete"]:
        notes.append("Харчова цінність неповна: не в усієї сировини заповнено ккал, білки, жири й вуглеводи.")
    return Report("Технологічна карта", filename, sections, meta, notes, landscape=True, language=UA)


def line_recipe(h: Header, target_kg: str, sections: list[dict[str, Any]], filename: str) -> Report:
    """Робоча рецептура для лінії: без цін, кожен НФ окремою таблицею з потребою на заміс."""
    cols = [
        Col("no", "№", "int", 5),
        Col("name", "Складник", width=44),
        Col("qty", "Кількість", "num", 12),
        Col("unit", "Од.", width=6),
        Col("mark", "Відмітка", width=12),
    ]
    out = []
    for sec in sections:
        rows = [
            {
                "no": i,
                "name": f"{ln['name']}{' (НФ)' if ln['type'] == 'SEMI' else ''}",
                "qty": ln["qty"],
                "unit": "кг" if ln["unit"] == "kg" else "шт",
            }
            for i, ln in enumerate(sec["lines"], 1)
        ]
        out.append(Section(title=f"{sec['name']} — {sec['need_kg']} кг", cols=cols, rows=rows))
    meta = [*_meta(h), ("Заміс, кг готового виробу", target_kg)]
    return Report("Робоча рецептура", filename, out, meta, language=UA)


def instruction(h: Header, number: str, sections: list[dict[str, Any]], m: TechMatrix, filename: str) -> Report:
    """Технологічна інструкція: розділи тексту (абзац — рядок); у розділі процесу — рецептура «сировина × НФ»."""
    meta = _meta(h)
    if number:
        meta.insert(0, ("Номер ТІ", number))
    out: list[Section] = []
    for i, sec in enumerate(sections, 1):
        paras = [p.strip() for p in (sec["text"] or "—").split("\n") if p.strip()]
        out.append(
            Section(title=f"{i}. {sec['title']}", cols=[Col("t", "Текст", width=120)], rows=[{"t": p} for p in paras])
        )
        if sec["key"] == "process":
            out.append(_matrix(m))
    return Report("Технологічна інструкція", filename, out, meta, landscape=True, language=UA)


def _signoff_rows(lines: list[SignoffLine], prices: bool) -> list[dict[str, Any]]:
    material = [ln for ln in lines if ln.type != "PACK"]
    packs = [ln for ln in lines if ln.type == "PACK"]
    return [
        {
            "name": f"{SIGNOFF_PREFIX.get(ln.type, '')} {ln.name}".strip(),
            "unit": "Кг" if ln.unit == "kg" else "шт",
            "qty": ln.qty,
            **({"price": ln.price, "cost": ln.cost} if prices else {}),
        }
        for ln in [*material, *packs]
    ]


def signoff_card(name: str, number: str, ean: str, card: SignoffCard, issue_texts: list[str], filename: str) -> Report:
    """Калькуляція «на підпис»: склад виробу на 1 шт з цінами, «Вартість разом», розшифровка кожного НФ на 1 кг."""
    head = [Col("name", "Найменування складових", width=44), Col("unit", "од. виміру", width=9)]
    head.append(Col("qty", "на 1 одиницю", "num", 12))
    rows = _signoff_rows(card.lines, prices=True)
    total = {"name": "Вартість разом" + ("" if card.complete else " (неповна)"), "cost": card.total}
    sections = [
        Section(
            title="Готова продукція",
            cols=[*head, Col("price", "ціна", "money", 11), Col("cost", "собівартість", "money", 12)],
            rows=[*rows, total],
            warn=lambda r: "price" in r and r.get("price") is None and "qty" in r,
        )
    ]
    for semi in card.semis:
        sub = _signoff_rows(semi.lines, prices=False)
        sub += [
            {"name": "Ітого:", "unit": "Кг", "qty": semi.total_kg},
            {"name": "Вихід:", "unit": "Кг", "qty": semi.yield_kg},
        ]
        sections.append(Section(title=f"Напівфабрикат: {semi.name} (одиниця виміру: Кг)", cols=head, rows=sub))
    meta: Meta = [
        ("Технологічна карта №", number or "—"),
        ("Найменування продукції", name),
        ("Одиниця виміру", "Шт" if card.basis == "pcs" else "Кг"),
        ("Штрих код", ean or "—"),
    ]
    notes = [*_issues(card.complete, issue_texts), "Розроблено: ______ (технолог)   Затверджено: «___» ______ 20__ р."]
    return Report("Калькуляція на підпис", filename, sections, meta, notes, language=UA)
