"""Документація не розходиться з кодом: матриця прав у docs/USER-GUIDE.md генерується з apps/core/rbac.py.

Оновити таблицю: `UPDATE_DOCS=1 python -m pytest tests/test_docs.py`.
"""

import os
import re
from pathlib import Path

from apps.core.rbac import MATRIX, ROLES

DOCS = Path(__file__).resolve().parents[2] / "docs"
GUIDE = DOCS / "USER-GUIDE.md"
BLOCK = re.compile(r"(<!-- rbac:begin -->\n)(.*?)(<!-- rbac:end -->)", re.S)

PERMS = {
    "view": "Перегляд сировини, рецептур і документів технолога",
    "view.prices": "Бачити ціни, собівартість і вартість",
    "view.lab": "Лабораторія: рецептури в розробці, пробні випікання",
    "ingredient.edit": "Сировина, пакування, категорії",
    "price.edit": "Закупівельні ціни",
    "recipe.edit": "Рецептури й версії: зміна, подання на погодження",
    "trial.edit": "Проробки «що-якщо» й акти списання сировини на проробку",
    "label.audit": "Перевірка макетів етикеток (сервіс етикеток): звірка з еталоном, макет у макет, переклад",
    "recipe.approve": "Затвердження й відхилення версій рецептур",
    "recipe.pricing": "Ціноутворення рецептур (накладні, націнка, ціна продажу)",
    "import": "Імпорт робочого файлу технолога (xlsx)",
    "integration": "Обмін з 1С",
    "reports": "Аналітика: динаміка цін і собівартості",
    "audit.view": "Журнал дій",
    "admin": "Адміністрування",
}


def render() -> str:
    roles = list(ROLES)
    head = "| Право | Що дозволяє | " + " | ".join(str(ROLES[r]) for r in roles) + " |\n"
    sep = "|---|---|" + "|".join(":-:" for _ in roles) + "|\n"
    rows = "".join(
        f"| `{p}` | {PERMS[p]} | " + " | ".join("✓" if r in MATRIX[p] else "" for r in roles) + " |\n" for p in MATRIX
    )
    return head + sep + rows


def test_every_permission_is_described() -> None:
    assert set(PERMS) == set(MATRIX)


def test_user_guide_matrix_is_up_to_date() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    m = BLOCK.search(text)
    assert m, "у docs/USER-GUIDE.md немає блоку <!-- rbac:begin --> … <!-- rbac:end -->"
    if os.environ.get("UPDATE_DOCS"):
        GUIDE.write_text(BLOCK.sub(lambda x: x[1] + render() + x[3], text), encoding="utf-8")
        return
    assert m[2] == render(), "Матриця прав застаріла: UPDATE_DOCS=1 python -m pytest tests/test_docs.py"


def test_docs_links_point_to_existing_files() -> None:
    root = DOCS.parent
    for md in [root / "README.md", *DOCS.glob("*.md")]:
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", md.read_text(encoding="utf-8")):
            if link.startswith(("http://", "https://", "mailto:")):
                continue
            assert (md.parent / link).exists(), f"{md.name}: бите посилання {link}"
