"""Асинхронне в'ю з async ORM: лічильники для шапки й «Огляду» одним запитом.

Лічильники збираються через `asyncio.gather` і async ORM (`acount`). Чесне застереження: async ORM Django
поки що виконує запити в одному потоці й на одному з'єднанні, тож самі запити до БД ідуть по черзі; користь
async тут у тому, що під ASGI-сервером (gunicorn + uvicorn, entrypoint.sh) в'ю не займає потік,
доки чекає на базу. Це звичайне async-в'ю Django (DRF не має асинхронних в'ю), тому автентифікація JWT і обмеження
частоти запитів викликаються тут явно.
"""

from __future__ import annotations

import asyncio
from typing import Any

from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken

from apps.catalog.models import Ingredient
from apps.core.throttling import AnonThrottle, UserThrottle
from apps.recipes.models import RecipeVersion

from .models import User
from .selectors import visible_notifications


def _jwt_user(request: HttpRequest) -> User | None:
    """Користувач за JWT із заголовка Authorization; None, якщо токена немає або він недійсний."""
    try:
        result = JWTAuthentication().authenticate(request)  # type: ignore[arg-type]
    except (InvalidToken, AuthenticationFailed):
        return None
    user = result[0] if result else None
    return user if isinstance(user, User) else None


async def _authenticate(request: HttpRequest) -> User | None:
    """JWT або сесія (адмінка, Swagger). Перевірка токена читає користувача з БД, тому йде в окремому потоці."""
    user = await sync_to_async(_jwt_user)(request)
    if user is None:
        session_user = await request.auser()
        user = session_user if isinstance(session_user, User) else None
    return user if user is not None and user.is_active else None


def _allowed(request: HttpRequest) -> bool:
    """Ті самі обмеження частоти, що й у в'ю DRF (за користувачем або за адресою для анонімних)."""
    throttle = UserThrottle() if request.user.is_authenticated else AnonThrottle()
    return throttle.allow_request(request, None)  # type: ignore[arg-type]


@require_GET
async def counters(request: HttpRequest) -> JsonResponse:
    """Лічильники користувача: непрочитані сповіщення, сировина без ціни чи харчової цінності, версії на погодженні."""
    user = await _authenticate(request)
    request.user = user or AnonymousUser()  # for the throttles and the request log
    if not await sync_to_async(_allowed)(request):
        return JsonResponse({"detail": _("Забагато запитів. Спробуйте пізніше.")}, status=429)
    if user is None:
        return JsonResponse({"detail": _("Облікові дані для автентифікації не надано.")}, status=401)
    notifications = visible_notifications(user).exclude(read_by=user)
    raw = Ingredient.objects.filter(kind="RAW")
    jobs: dict[str, Any] = {
        "unread": notifications.acount(),
        "no_price": raw.filter(prices__isnull=True).acount(),
        "no_nutrition": raw.filter(protein__isnull=True).acount(),
    }
    if user.has_role_perm("recipe.approve"):
        jobs["pending_versions"] = RecipeVersion.objects.filter(
            status="PENDING", recipe__deleted_at__isnull=True
        ).acount()
    values = await asyncio.gather(*jobs.values())
    return JsonResponse(dict(zip(jobs, values, strict=True)))
