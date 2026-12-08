"""Розбір параметрів запиту для звітів: некоректне значення — 400 з повідомленням для поля, ніколи не 500."""

from __future__ import annotations

from datetime import date

from django.utils.translation import gettext as _
from rest_framework.exceptions import ValidationError
from rest_framework.request import Request


def date_param(request: Request, name: str, default: date) -> date:
    value = request.query_params.get(name)
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise ValidationError({name: _("Очікується дата РРРР-ММ-ДД.")}) from e


def int_param(request: Request, name: str, required: bool = False) -> int | None:
    value = request.query_params.get(name)
    if value in (None, ""):
        if required:
            raise ValidationError({name: _("Обов'язковий параметр.")})
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as e:
        raise ValidationError({name: _("Очікується ціле число.")}) from e


def period(request: Request, default_from: date, default_to: date) -> tuple[date, date]:
    d_to = date_param(request, "date_to", default_to)
    d_from = date_param(request, "date_from", default_from)
    if d_from > d_to:
        raise ValidationError({"date_from": _("Початок періоду пізніше за кінець.")})
    return d_from, d_to
