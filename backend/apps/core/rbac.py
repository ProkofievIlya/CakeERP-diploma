"""Ролі й матриця прав робочого місця технолога.

Права перевіряються на сервері для кожного запиту (apps.core.permissions.RolePermission).
"""

from django.utils.translation import gettext_lazy as _l

ROLES = {
    "ADMIN": _l("Адміністратор"),
    "HEAD_TECHNOLOGIST": _l("Головний технолог"),
    "TECHNOLOGIST": _l("Технолог"),
    "ECONOMIST": _l("Економіст"),
    "PRODUCTION": _l("Майстер виробництва"),
    "VIEWER": _l("Перегляд"),
}

ALL = list(ROLES)
_TECH = ["ADMIN", "HEAD_TECHNOLOGIST", "TECHNOLOGIST"]
_MONEY = [*_TECH, "ECONOMIST"]

MATRIX: dict[str, list[str]] = {
    "view": ALL,
    # purchase prices and planned cost are commercial data: the production line does not see them
    "view.prices": _MONEY,
    "view.lab": _MONEY,
    "ingredient.edit": _TECH,
    "price.edit": ["ADMIN", "HEAD_TECHNOLOGIST", "ECONOMIST"],
    "recipe.edit": _TECH,
    # trials ("what-if" scenarios) and write-off acts for them
    "trial.edit": _TECH,
    # label checks in the label service (services/labels): layout vs reference, layout vs layout, translation
    "label.audit": _TECH,
    "recipe.approve": ["ADMIN", "HEAD_TECHNOLOGIST"],
    "recipe.pricing": ["ADMIN", "HEAD_TECHNOLOGIST", "ECONOMIST"],
    "import": ["ADMIN", "HEAD_TECHNOLOGIST"],
    "integration": ["ADMIN", "HEAD_TECHNOLOGIST", "ECONOMIST"],
    "reports": _MONEY,
    "audit.view": ["ADMIN", "HEAD_TECHNOLOGIST"],
    "admin": ["ADMIN"],
}


def has_perm(role: str | None, perm: str) -> bool:
    return bool(role) and role in MATRIX.get(perm, [])


def perms_for(role: str) -> list[str]:
    return sorted(p for p, roles in MATRIX.items() if role in roles)
