"""Додаткові властивості ТМЦ з 1С (табличну частину «ДопСвойства» довідника ТМЦ) і що з них бере програма.

У конфігурації 1С підприємства немає окремого реквізиту терміну придатності: його ведуть як додаткову властивість,
а назви властивостей задають користувачі 1С. Тому обробка надсилає всі властивості рядками «назва — значення»,
а тут програма знаходить серед них термін придатності за назвою. Чисті функції без доступу до бази.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_PROPS = 50
# «Срок годности», «Срок хранения», «Термін придатності», «Термін зберігання» (російською або українською)
_SHELF_NAME = re.compile(r"(срок|термін|термин).{0,12}(годн|придат|хранен|зберіг)", re.IGNORECASE)
_NUMBER = re.compile(r"(\d+(?:[.,]\d+)?)\s*([^\d\s.,]*)")
# Unit words of a shelf life, as hours in one unit; the key is the beginning of the word.
_UNITS = (
    ("год", 1), ("час", 1), ("ч", 1), ("h", 1),
    ("доб", 24), ("діб", 24), ("дні", 24), ("сут", 24), ("дн", 24), ("ден", 24), ("d", 24),
    ("тиж", 168), ("нед", 168),
    ("міс", 720), ("мес", 720),
)  # fmt: skip
# Without a unit: a small number is days («5»), a large one is hours («72»): pastry is not kept 72 days.
DAYS_WITHOUT_UNIT_MAX = 31


def props_dict(raw: Any) -> dict[str, str]:
    """Властивості з пакета: список {"name", "value"} (як надсилає обробка) або об'єкт; порожні пропускаються."""
    pairs: list[tuple[Any, Any]] = []
    if isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, list):
        pairs = [(p.get("name"), p.get("value")) for p in raw if isinstance(p, dict)]
    out: dict[str, str] = {}
    for name, value in pairs[:MAX_PROPS]:
        key, val = str(name or "").strip()[:100], str(value if value is not None else "").strip()[:255]
        if key and val:
            out[key] = val
    return out


def shelf_life_hours(props: dict[str, str]) -> int | None:
    """Термін придатності в годинах з властивостей «Срок годности, часы» / «Срок годности, дни» / «Термін
    придатності»; одиниця — з назви властивості або зі значення. Години мають перевагу. Не знайдено — None."""
    found: list[tuple[int, int]] = []  # (priority, hours)
    for name, value in props.items():
        if not _SHELF_NAME.search(name):
            continue
        unit = name.lower().rpartition(",")[2].strip() if "," in name else ""
        hours = parse_hours(value, unit)
        if hours is not None:
            found.append((0 if _unit_factor(unit) == 1 else 1, hours))
    return min(found)[1] if found else None


def storage_text(props: dict[str, str]) -> str:
    """Умови зберігання з властивості «Температура хранения» («+6» → «за температури +6 °C»); інакше — ""."""
    for name, value in props.items():
        low = name.lower()
        if ("температур" in low) and ("хранен" in low or "зберіг" in low):
            v = value.strip()
            if not v:
                return ""
            return f"за температури {v}" + ("" if "°" in v or "c" in v.lower() or "с" in v.lower() else " °C")
    return ""


def normative_doc(props: dict[str, str]) -> str:
    """Нормативний документ (ДСТУ, ТУ) з властивості «Нормативный документ»; інакше — ""."""
    for name, value in props.items():
        if "норматив" in name.lower() and "док" in name.lower():
            return value.strip()[:255]
    return ""


def _unit_factor(word: str) -> int | None:
    word = word.strip().lower()
    return next((f for prefix, f in _UNITS if word.startswith(prefix)), None) if word else None


def parse_hours(text: str, unit: str = "") -> int | None:
    """«72 год» → 72, «5 діб» → 120, «1 міс» → 720; «168» з одиницею «часы» → 168, «50» з «дни» → 1200;
    без одиниці мале число — доби, велике — години («5» → 120, «72» → 72); «» → None."""
    m = _NUMBER.search(text.replace("\xa0", " "))
    if not m:
        return None
    try:
        value = Decimal(m.group(1).replace(",", "."))
    except InvalidOperation:
        return None
    if value <= 0:
        return None
    factor = _unit_factor(m.group(2)) or _unit_factor(unit)
    if factor is None:
        factor = 24 if value <= DAYS_WITHOUT_UNIT_MAX else 1
    return int((value * factor).to_integral_value())


def discontinued(group_path: str) -> bool:
    """ТМЦ лежить у групі «Знято з виробництва» / «Снято с производства» (на будь-якому рівні)."""
    g = group_path.lower()
    return "знято з вироб" in g or "снято с произв" in g or ("знят" in g and "вироб" in g)
