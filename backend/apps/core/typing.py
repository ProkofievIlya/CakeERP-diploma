"""Спільні допоміжні типи."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser
from rest_framework.exceptions import NotAuthenticated
from rest_framework.request import Request

from .models import User

#: who did it: a signed-in user, or nobody (scheduled task, system)
type Actor = User | AnonymousUser | None


def request_user(request: Request) -> User:
    """Користувач, що увійшов, для API-запиту: RolePermission пропускає лише автентифікованих."""
    user = request.user
    if not isinstance(user, User):  # pragma: no cover - guarded by RolePermission
        raise NotAuthenticated  # 401 with DRF's own translated message, never a 500
    return user


def request_body(request: Request) -> dict[str, Any]:
    """JSON-об'єкт тіла запиту; будь-що інше (список, порожнє тіло) читається як порожній об'єкт."""
    data = request.data
    return data if isinstance(data, dict) else {}
