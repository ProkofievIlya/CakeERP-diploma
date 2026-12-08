"""Читання спільних даних ядра без N+1: сповіщення, видимі користувачу."""

from __future__ import annotations

from django.db.models import Min, QuerySet
from django.db.models.functions import Length, Substr

from .models import Notification, User


def visible_notifications(user: User) -> QuerySet[Notification]:
    """Сповіщення, які бачить користувач.

    Сповіщення створюються по одному на роль (ключ «<подія>:<роль>»). Звичайний користувач бачить копії своєї ролі.
    Суперкористувач бачить усі події, але кожну один раз: одну копію на ключ події, а не по копії на кожну роль.
    """
    if not user.is_superuser:
        return Notification.objects.filter(role=user.role)
    first = (
        Notification.objects.annotate(event=Substr("key", 1, Length("key") - Length("role") - 1))
        .values("event")
        .annotate(first=Min("pk"))
        .values("first")
    )
    return Notification.objects.filter(pk__in=first)
