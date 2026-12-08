"""Вивантаження журналу дій і списку користувачів у PDF і Excel (`?format=pdf|xlsx`)."""

from django.utils.translation import gettext_lazy as _l

from .export import Col, Part, Spec
from .rbac import ROLES

AUDIT = Spec(
    title=_l("Журнал дій"),
    filename="zhurnal-dii",
    parts=(
        Part(
            cols=(
                Col("at", _l("Коли"), "datetime", width=15),
                Col("user", _l("Хто"), width=20),
                Col("action_label", _l("Дія"), width=14),
                Col("entity_label", _l("Що"), width=20),
                Col("entity_id", _l("Номер запису"), "int", width=10),
            )
        ),
    ),
)

USERS = Spec(
    title=_l("Користувачі"),
    filename="korystuvachi",
    filters={"search": _l("Пошук"), "role": (_l("Роль"), ROLES)},
    parts=(
        Part(
            cols=(
                Col("full_name", _l("ПІБ"), width=30),
                Col("username", _l("Логін"), width=16),
                Col("role", _l("Роль"), choices=ROLES, width=18),
                Col("position", _l("Посада"), width=20),
                Col("email", _l("Email"), width=24),
                Col("phone", _l("Телефон"), width=15),
                Col("is_active", _l("Активний"), "bool", width=9),
                Col("last_login", _l("Останній вхід"), "datetime", width=15),
            ),
            warn=lambda r: not r.get("is_active"),
        ),
    ),
)
