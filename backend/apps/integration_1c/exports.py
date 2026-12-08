"""Вивантаження журналу обміну з 1С і списку «Зіставлення з 1С» у PDF і Excel (`?format=pdf|xlsx`)."""

from typing import Any

from django.utils.translation import gettext_lazy as _l

from apps.catalog.domain import ITEM_KINDS, UNITS
from apps.core.export import Col, Part, Spec
from apps.recipes.models import KINDS


def _stats(r: Any) -> str:
    s = r.get("stats") or {}
    return ", ".join(f"{k}: {v}" for k, v in s.items() if not isinstance(v, dict | list)) if isinstance(s, dict) else ""


def _errors(r: Any) -> int:
    return len(r.get("errors") or [])


EXCHANGE_LOG = Spec(
    title=_l("Журнал обміну з 1С"),
    filename="zhurnal-obminu",
    parts=(
        Part(
            cols=(
                Col("started_at", _l("Початок"), "datetime", width=15),
                Col("finished_at", _l("Кінець"), "datetime", width=15),
                Col("direction_title", _l("Напрям"), width=14),
                Col("source_title", _l("Джерело"), width=16),
                Col("status_title", _l("Стан"), width=12),
                Col("user_name", _l("Хто"), width=18),
                Col("filename", _l("Файл"), width=20),
                Col(_errors, _l("Помилок"), "int", width=9),
                Col(_stats, _l("Підсумок"), width=40),
            ),
            warn=lambda r: r.get("status") == "ERROR",
        ),
    ),
)


def _best(r: Any) -> Any:
    c = r.get("candidates") or []
    return c[0].get("name") if c else None


def _best_code(r: Any) -> Any:
    c = r.get("candidates") or []
    return c[0].get("code_1c") if c else None


UNMATCHED = Spec(
    title=_l("Зіставлення з 1С"),
    filename="zistavlennia-1c",
    filters={"search": _l("Пошук")},
    parts=(
        Part(
            cols=(
                Col("name", _l("Найменування з файлу технолога"), width=40),
                Col("kind", _l("Вид"), choices={**ITEM_KINDS, **KINDS}, width=14),
                Col("unit", _l("Одиниця"), choices=UNITS, width=9),
                Col("used_in", _l("У рецептурах"), "int", width=11),
                Col(_best, _l("Найближче в 1С"), width=40),
                Col(_best_code, _l("Код 1С"), width=11),
            )
        ),
    ),
)
