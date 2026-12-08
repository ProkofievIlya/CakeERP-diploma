"""Друковані форми технолога: калькуляційна карта й калькуляція «на підпис» (з цінами), техкарта (без цін), PDF.

Офіційні документи підприємства завжди державною мовою (українською), незалежно від мови інтерфейсу.
Блок «Затверджую» лишає порожні рядки для посади й підпису: імена в програму не вписуються.
Розрахунок — лише з calc.py (RecipeCalc, pricing, solids_summary); тут тільки верстка.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.catalog.domain import ALLERGENS
from apps.core.fonts import register_fonts

from .calc import THOUSAND, Pricing, RecipeCalc, SignoffCard, SignoffLine, TechMatrix, q

UNITS = {"g": "г", "pcs": "шт"}
TYPES = {"RAW": "Сировина", "SEMI": "Напівфабрикат", "PACK": "Упаковка"}


def _q(x: Decimal | None, places: int = 2) -> str | None:
    """Число для документа з комою (державний стандарт оформлення); None — невідоме."""
    v = q(x, places)
    return None if v is None else v.replace(".", ",")


def _fonts() -> None:
    register_fonts()


def _styles() -> dict[str, ParagraphStyle]:
    _fonts()  # paragraphs resolve the font family as soon as they are created
    base = ParagraphStyle("base", fontName="DejaVu", fontSize=9, leading=12)
    return {
        "base": base,
        "small": ParagraphStyle("small", parent=base, fontSize=8, leading=10, textColor=colors.HexColor("#555555")),
        "title": ParagraphStyle("title", parent=base, fontName="DejaVu-Bold", fontSize=14, leading=18, spaceAfter=4),
        "h2": ParagraphStyle("h2", parent=base, fontName="DejaVu-Bold", fontSize=10, leading=14, spaceBefore=8),
        "right": ParagraphStyle("right", parent=base, alignment=TA_RIGHT),
    }


@dataclass
class Header:
    """Шапка документа: що це, яка рецептура й версія, коли сформовано."""

    title: str
    recipe: str
    code: str
    version: str
    yield_g: Decimal
    piece_mass_g: Decimal | None
    on_date: date


def _approve_block(st: dict[str, ParagraphStyle], width: float = 180) -> Table:
    lines = [
        Paragraph("ЗАТВЕРДЖУЮ", st["right"]),
        Paragraph("_______________________________", st["right"]),
        Paragraph("(посада)", ParagraphStyle("pos", parent=st["small"], alignment=TA_RIGHT)),
        Paragraph("_____________ / _______________", st["right"]),
        Paragraph("«____» ______________ 20___ р.", st["right"]),
    ]
    t = Table([[None, lines]], colWidths=[(width - 80) * mm, 80 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def _head(h: Header, st: dict[str, ParagraphStyle], width: float = 180) -> list[Any]:
    company = getattr(settings, "COMPANY_NAME", "")
    out: list[Any] = []
    if company:
        out.append(Paragraph(company, st["small"]))
    out += [_approve_block(st, width), Spacer(1, 4 * mm), Paragraph(h.title, st["title"])]
    facts = [f"<b>{h.recipe}</b>"]
    if h.code:
        facts.append(f"№ рецептури: {h.code}")
    facts.append(f"Версія: {h.version}")
    out.append(Paragraph(" · ".join(facts), st["base"]))
    mass = f"Вихід партії: {_q(h.yield_g / THOUSAND, 3)} кг"
    if h.piece_mass_g:
        mass += f" · маса 1 шт: {_q(h.piece_mass_g, 0)} г"
    out += [Paragraph(f"{mass} · сформовано {h.on_date:%d.%m.%Y}", st["small"]), Spacer(1, 3 * mm)]
    return out


def _table(rows: list[list[Any]], widths: list[float], total_rows: int = 0, align_from: int = 2) -> Table:
    t = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1)
    style = [
        ("FONTNAME", (0, 0), (-1, -1), "DejaVu"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("FONTNAME", (0, 0), (-1, 0), "DejaVu-Bold"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f2ede6")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    if align_from < len(widths):  # numbers to the right, text columns stay left
        style += [("ALIGN", (align_from, 1), (-1, -1), "RIGHT")]
    if total_rows:
        style += [("FONTNAME", (0, -total_rows), (-1, -1), "DejaVu-Bold")]
    t.setStyle(TableStyle(style))
    return t


def _build(story: list[Any], title: str, landscape_page: bool = False) -> bytes:
    _fonts()
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4) if landscape_page else A4,
        leftMargin=15 * mm, rightMargin=15 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
        title=title, author=getattr(settings, "COMPANY_NAME", "") or "CakeERP",
    )  # fmt: skip
    doc.build(story)
    return buf.getvalue()


def _issues(c: RecipeCalc, texts: list[str], st: dict[str, ParagraphStyle]) -> list[Any]:
    if c.complete:
        return []
    return [
        Spacer(1, 3 * mm),
        Paragraph("<b>Увага: розрахунок неповний.</b> " + "; ".join(texts[:8]), st["small"]),
    ]


def costing_card(h: Header, c: RecipeCalc, p: Pricing, issue_texts: list[str]) -> bytes:
    """Калькуляційна карта: склад партії з нормами, цінами й сумами; собівартість і ціна на 1 кг або 1 шт."""
    st = _styles()
    story = _head(h, st)
    rows: list[list[Any]] = [["№", "Найменування", "Од.", "Норма на партію", "Ціна за од.", "Сума, грн"]]
    for ln in c.lines:
        per_kg = ln.unit_cost * THOUSAND if ln.unit_cost is not None and ln.unit == "g" else ln.unit_cost
        qty = ln.qty / THOUSAND if ln.unit == "g" else ln.qty
        rows.append(
            [
                ln.index + 1,
                Paragraph(f"{ln.name or '—'} <font size=7 color='#777777'>({TYPES.get(ln.type, ln.type)})</font>",
                          st["base"]),
                "кг" if ln.unit == "g" else UNITS.get(ln.unit, ln.unit),
                _q(qty, 3),
                _q(per_kg, 2) or "немає ціни",
                _q(ln.cost, 2) or "—",
            ]
        )  # fmt: skip
    rows.append(["", "Сировина й напівфабрикати", "", "", "", _q(c.material_cost, 2)])
    rows.append(["", "Упаковка", "", "", "", _q(c.packaging_cost, 2)])
    story.append(_table(rows, [9, 70, 11, 32, 32, 26], total_rows=2))
    basis = "1 шт" if p.basis == "pcs" else "1 кг"
    summary = [
        [f"На {basis}", "грн"],
        ["Сировина", _q(p.material, 2) or "—"],
        ["Накладні витрати", _q(p.overhead, 2) or "—"],
        ["Упаковка", _q(p.packaging, 2) or "—"],
        ["Повна собівартість", _q(p.full_cost, 2) or "—"],
        ["Рекомендована ціна (з націнкою)", _q(p.recommended_price, 2) or "—"],
        ["Фактична ціна продажу", _q(p.actual_price, 2) or "—"],
        ["Маржа, %", _q(p.margin_pct, 2) or "—"],
    ]
    story += [Paragraph("Підсумок", st["h2"]), _table(summary, [80, 30])]
    story += _issues(c, issue_texts, st)
    story += [
        Spacer(1, 10 * mm),
        Paragraph("Склав: ______________________  Перевірив: ______________________", st["base"]),
    ]
    return _build(story, f"Калькуляційна карта — {h.recipe}")


def tech_card(
    h: Header,
    d: dict[str, Any],
    m: TechMatrix,
    c: RecipeCalc,
    packs: list[tuple[str, str]],
    storage: str,
    shelf_life_hours: int | None,
    issue_texts: list[str],
) -> bytes:
    """Технологічна карта за зразком технолога: рецептура «сировина × НФ» у натурі й у сухих, жир і цукор, вихід;
    розділи 1–6 (органолептика, фізико-хімічні, мікробіологія, токсичні, мікотоксини, енергетична цінність)."""
    st = _styles()
    if d.get("number"):
        h = Header(**{**h.__dict__, "code": "", "title": f"{h.title}<br/>Рецептура № {d['number']}"})
    story = _head(h, st, 267)
    story += [Paragraph("Рецептура (кг на партію; нетто в момент закладки)", st["h2"]), _matrix(m, st)]
    if packs:
        story += [Paragraph("Пакування", st["h2"])]
        story.append(_table([["Найменування", "Кількість"], *[[a, b] for a, b in packs]], [200, 40]))
    story += [Paragraph(f"1. Характеристика виробу: {h.recipe}", st["h2"])]
    story.append(_table([["Назва показника", "Характеристика"]] + [
        [x["title"], Paragraph(x["value"] or "—", st["base"])] for x in d["organoleptic"]
    ], [60, 200]))  # fmt: skip
    story += [Paragraph("2. Фізико-хімічні показники якості", st["h2"])]
    pc = d["physchem"]
    head = ["Показник", "Допуск"] + [col["title"] for col in pc["columns"]]
    rows: list[list[Any]] = [[Paragraph(x, st["base"]) for x in head]]
    rows.extend(
        [Paragraph(row["title"], st["base"]), row.get("tolerance") or ""]
        + [row["values"].get(col["key"]) or "—" for col in pc["columns"]]
        for row in [*pc["rows"], *pc["extra"]]
    )
    other = (260 - 110 - 20) / max(len(pc["columns"]), 1)
    story.append(_table(rows, [110, 20] + [other] * len(pc["columns"])))
    story += [Paragraph("3. Мікробіологічні показники", st["h2"])]
    story.append(_table([["Показник", "Норма"]] + [[x["title"], x["value"] or "—"] for x in d["micro"]], [160, 100]))
    story += [Paragraph("4. Вміст токсичних елементів", st["h2"])]
    story.append(_table(
        [["Назва токсичного елемента", "Допустимий рівень, мг/кг, не більше ніж", "Метод контролю"]]
        + [[x["name"], x["level"], x["method"]] for x in d["toxic"]],
        [70, 80, 110],
        align_from=99,
    ))  # fmt: skip
    story += [Paragraph("5. Вміст мікотоксинів і пестицидів, мг/кг, не більше ніж", st["h2"])]
    story.append(Paragraph(d["mycotoxins"] or "—", st["base"]))
    e = d["energy"]
    story += [Paragraph("6. Енергетична цінність у 100 г продукту", st["h2"])]
    story.append(_table(
        [["Білки, г", "Жири, г", "Вуглеводи, г", "Енергетична цінність, ккал / кДж"],
         [e["protein"], e["fat"], e["carbs"], f"{e['kcal']} ккал / {e['kj']} кДж"]],
        [45, 45, 45, 125],
    ))  # fmt: skip
    if not e["complete"]:
        story.append(
            Paragraph(
                "Харчова цінність неповна: не в усієї сировини заповнено ккал, білки, жири й вуглеводи.", st["small"]
            )
        )
    allergens = ", ".join(str(ALLERGENS.get(a, a)) for a in c.allergens)
    if c.allergens_unverified:
        # «немає» only when every raw material was checked: otherwise the list may be incomplete
        allergens = (f"{allergens}. " if allergens else "") + (
            "Алергени не підтверджено технологом для сировини: "
            + ", ".join(c.allergens_unverified[:10])
            + (f" і ще {len(c.allergens_unverified) - 10}" if len(c.allergens_unverified) > 10 else "")
        )
    allergens = allergens or "немає"
    may = ", ".join(str(ALLERGENS.get(a, a)) for a in c.may_contain)
    keep = storage or "—"
    if shelf_life_hours:
        keep += f"; термін придатності {shelf_life_hours} год"
    story += [
        Paragraph("Алергени", st["h2"]),
        Paragraph(allergens + (f". Може містити: {may}" if may else ""), st["base"]),
        Paragraph("Умови зберігання", st["h2"]),
        Paragraph(keep, st["base"]),
    ]
    story += _issues(c, issue_texts, st)
    story += [Spacer(1, 10 * mm), Paragraph("Технолог: ______________________", st["base"])]
    return _build(story, f"Технологічна карта — {h.recipe}", landscape_page=True)


def _kg(g: Decimal | None) -> str:
    return "" if g is None or g == 0 else _q(g / THOUSAND, 4) or ""


def _matrix(m: TechMatrix, st: dict[str, ParagraphStyle]) -> Table:
    """Таблиця «сировина × НФ» як у зразку технолога."""
    small = ParagraphStyle("cell", parent=st["base"], fontSize=7.5, leading=9)
    head = ["№", "Найменування сировини", "СР, %"] + [c.title for c in m.columns]
    head += ["У натурі", "У сухих", "Жир, %", "Жир, факт", "Цукор, %", "Цукор, факт"]
    rows: list[list[Any]] = [[Paragraph(x, small) for x in head]]
    for i, r in enumerate(m.rows, 1):
        rows.append(
            [i, Paragraph(r.name, small), _q(r.dry_pct, 1) or "—", *[_kg(v) for v in r.by_column],
             _kg(r.total_g), _kg(r.dry_g) or "—", _q(r.fat_pct, 1) or "—", _kg(r.fat_g),
             _q(r.sugar_pct, 1) or "—", _kg(r.sugar_g)]
        )  # fmt: skip
    rows.append(["", "Разом", "", *[_kg(v) for v in m.column_totals], _kg(m.total_g), _kg(m.dry_g) or "—", "",
                 _kg(m.fat_g) or "—", "", _kg(m.sugar_g) or "—"])  # fmt: skip
    rows.append(["", "Вихід готового виробу", "", *[_kg(col.output_g) for col in m.columns], _kg(m.yield_g),
                 "", "", "", "", ""])  # fmt: skip
    fat = _q(m.fat_on_dry_pct, 2) or "—"
    sugar = _q(m.sugar_on_dry_pct, 2) or "—"
    rows.append(["", Paragraph(f"Х жиру на СР = {fat} %; Х цукру на СР = {sugar} %", small), *[""] * (len(head) - 2)])
    n = len(m.columns)
    fixed = 8 + 52 + 12 + 6 * 17
    col_w = max(16.0, (267 - fixed) / max(n, 1))
    t = _table(rows, [8, 52, 12] + [col_w] * n + [17] * 6, total_rows=3)
    t.setStyle(TableStyle([("SPAN", (1, len(rows) - 1), (-1, len(rows) - 1)), ("FONTSIZE", (0, 0), (-1, -1), 7.5)]))
    return t


def line_recipe(h: Header, target_kg: str, sections: list[dict[str, Any]]) -> bytes:
    """Робоча рецептура для лінії: без цін, кожен НФ окремою таблицею з потребою на заміс."""
    st = _styles()
    story = _head(h, st)
    story.append(Paragraph(f"Заміс: <b>{target_kg} кг</b> готового виробу", st["base"]))
    for sec in sections:
        story.append(Paragraph(f"{sec['name']} — {sec['need_kg']} кг", st["h2"]))
        rows: list[list[Any]] = [["№", "Складник", "Кількість", "Од.", "Відмітка"]]
        for i, ln in enumerate(sec["lines"], 1):
            unit = "кг" if ln["unit"] == "kg" else "шт"
            rows.append([i, Paragraph(f"{ln['name']}{' (НФ)' if ln['type'] == 'SEMI' else ''}", st["base"]),
                         ln["qty"], unit, ""])  # fmt: skip
        story.append(_table(rows, [9, 105, 28, 14, 24]))
    story += [
        Spacer(1, 10 * mm),
        Paragraph("Видав: ______________________  Прийняв: ______________________", st["base"]),
    ]
    return _build(story, f"Робоча рецептура — {h.recipe}")


def instruction(h: Header, number: str, sections: list[dict[str, Any]], m: TechMatrix) -> bytes:
    """Технологічна інструкція: шапка, розділи тексту; у розділі процесу — рецептура «сировина × НФ»."""
    st = _styles()
    if number:
        h = Header(**{**h.__dict__, "title": f"{h.title} {number}"})
    story = _head(h, st, 267)
    for i, sec in enumerate(sections, 1):
        story.append(Paragraph(f"{i}. {sec['title']}", st["h2"]))
        if sec["key"] == "process":
            story += [Paragraph("Рецептура (кг на партію; нетто в момент закладки)", st["base"]), _matrix(m, st)]
            story.append(Spacer(1, 2 * mm))
        for para in (sec["text"] or "—").split("\n"):
            if para.strip():
                story.append(Paragraph(para.strip(), st["base"]))
    story += [Spacer(1, 10 * mm), Paragraph("Розробив: ______________________", st["base"])]
    return _build(story, f"Технологічна інструкція — {h.recipe}", landscape_page=True)


SIGNOFF_SIGNERS = 5  # rows of «Узгоджено» on the technologist's card
SIGNOFF_PREFIX = {"RAW": "Сировина", "SEMI": "Н/Ф", "PACK": "Витрат. мат."}


def _norm(x: Decimal) -> str:
    """Норма як у картці технолога: до 6 знаків без зайвих нулів, але не менше 3 (0,040; 0,0017; 1,000)."""
    text = format(x.quantize(Decimal("0.000001")).normalize(), "f")
    whole, _, frac = text.partition(".")
    return f"{whole},{frac.ljust(3, '0')}"


@dataclass
class Sku:
    """Що друкується в шапці картки «на підпис»: номер, одиниця, штрихкод і мережа."""

    number: str
    ean: str
    label: str


def _signoff_rows(lines: list[SignoffLine], st: dict[str, ParagraphStyle], prices: bool) -> list[list[Any]]:
    rows: list[list[Any]] = []
    material = [ln for ln in lines if ln.type != "PACK"]
    packs = [ln for ln in lines if ln.type == "PACK"]
    for group in (material, packs):
        if rows and group:
            rows.append([""] * (5 if prices else 3))  # the empty row before packaging, as on the paper card
        for ln in group:
            row: list[Any] = [
                Paragraph(escape(f"{SIGNOFF_PREFIX.get(ln.type, '')} {ln.name}".strip()), st["base"]),
                "Кг" if ln.unit == "kg" else "шт",
                _norm(ln.qty),
            ]
            if prices:
                row += [_q(ln.price, 2) or "немає ціни", _q(ln.cost, 2) or "—"]
            rows.append(row)
    return rows


def signoff_card(name: str, sku: Sku, card: SignoffCard, issue_texts: list[str], on_date: date) -> bytes:
    """Калькуляція «на підпис» за зразком технолога: шапка «Розроблено / Затверджено», склад виробу на 1 шт з цінами,
    розшифровка кожного НФ на 1 кг виходу («Ітого», «Вихід») і блок «Узгоджено». Імена не вписуються: лише лінії."""
    st = _styles()
    company = getattr(settings, "COMPANY_NAME", "")
    story: list[Any] = []
    if company:
        story.append(Paragraph(f"<b>{escape(company)}</b>", st["base"]))
    head = Table(
        [
            [Paragraph("Розроблено:", st["base"]), Paragraph("Затверджено:", st["base"])],
            [
                Paragraph("______________________ (технолог)", st["base"]),
                Paragraph("«____» ______________ 20___ р.", st["base"]),
            ],
        ],
        colWidths=[90 * mm, 90 * mm],
    )
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [Spacer(1, 2 * mm), head, Spacer(1, 4 * mm)]
    number = sku.number or "____"
    story.append(Paragraph(f"Технологічна карта № {number}", ParagraphStyle("c", parent=st["title"], alignment=1)))
    basis = "Шт" if card.basis == "pcs" else "Кг"
    ean = " ".join(x for x in (sku.ean, f"«{sku.label}»" if sku.label else "") if x) or "—"
    facts = Table(
        [
            ["Найменування продукції", Paragraph(f"<b>{escape(name)}</b>", st["base"])],
            ["Одиниця виміру", basis],
            ["Штрих код", ean],
        ],
        colWidths=[45 * mm, 135 * mm],
    )
    facts.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "DejaVu"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [facts, Paragraph("Готова продукція", st["h2"])]
    bold = ParagraphStyle("hb", parent=st["base"], fontName="DejaVu-Bold", fontSize=8.5, leading=10)
    head_row = [
        Paragraph(x, bold) for x in ("Найменування складових", "од. виміру", "на 1 одиницю", "ціна", "собівартість")
    ]
    rows: list[list[Any]] = [head_row, *_signoff_rows(card.lines, st, prices=True)]
    total = _q(card.total, 2) or "—"
    if card.total is not None and not card.complete:
        total += " (неповна)"
    rows.append(["Вартість разом", "", "", "", total])
    story.append(_table(rows, [78, 18, 28, 24, 32], total_rows=1, align_from=2))
    for semi in card.semis:
        story += [
            Paragraph("Напівфабрикат", st["h2"]),
            Paragraph(f"Найменування напівфабрикату: <b>{escape(semi.name)}</b> · одиниця виміру: Кг", st["base"]),
            Spacer(1, 1 * mm),
        ]
        sub: list[list[Any]] = [[Paragraph(x, bold) for x in ("Найменування складових", "од. виміру", "на 1 одиницю")]]
        sub += _signoff_rows(semi.lines, st, prices=False)
        sub += [["Ітого:", "Кг", _norm(semi.total_kg)], ["Вихід:", "Кг", _norm(semi.yield_kg)]]
        story.append(_table(sub, [120, 25, 35], total_rows=2, align_from=2))
    story += _issues_texts(card.complete, issue_texts, st)
    signers = Table(
        [["______________________________", "підпис ______________"] for _ in range(SIGNOFF_SIGNERS)],
        colWidths=[100 * mm, 80 * mm],
        rowHeights=[7 * mm] * SIGNOFF_SIGNERS,
    )
    signers.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "DejaVu"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [
        Spacer(1, 6 * mm),
        KeepTogether(  # the signatures never split from their heading
            [Paragraph("<b>Узгоджено</b>", st["base"]), Spacer(1, 2 * mm), signers,
             Paragraph(f"Сформовано {on_date:%d.%m.%Y}", st["small"])]
        ),
    ]  # fmt: skip
    return _build(story, f"Калькуляція на підпис — {name}")


def _issues_texts(complete: bool, texts: list[str], st: dict[str, ParagraphStyle]) -> list[Any]:
    if complete:
        return []
    return [
        Spacer(1, 3 * mm),
        Paragraph("<b>Увага: розрахунок неповний.</b> " + "; ".join(texts[:8]), st["small"]),
    ]
