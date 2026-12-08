"""WebSocket `/ws/live/`: живі події для інтерфейсу (сповіщення, хід обміну з 1С), див. apps/core/live.py.

Браузер не може додати заголовок Authorization до WebSocket, а токен у адресі потрапив би в журнали проксі.
Тому access-токен JWT передається другим підпротоколом: `new WebSocket(url, ["cakeerp", token])`; сервер
відповідає підпротоколом `cakeerp`. З'єднання без дійсного токена відхиляється. Токен живе 30 хвилин: після
цього сервер закриває з'єднання кодом 4401, і клієнт під'єднується знову з оновленим токеном.
"""

from __future__ import annotations

import json
import time
from typing import Any

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import AccessToken

from . import live
from .models import User

PROTOCOL = "cakeerp"
CLOSE_EXPIRED = 4401  # the access token expired: reconnect with a fresh one


def user_from_token(token: str) -> tuple[User, float] | None:
    """Активний користувач і час закінчення токена (Unix); None, якщо токен недійсний чи користувача немає."""
    try:
        access = AccessToken(token)  # type: ignore[arg-type]
        user = JWTAuthentication().get_user(access)
    except (TokenError, Exception):
        return None
    if not isinstance(user, User) or not user.is_active:
        return None
    return user, float(access["exp"])


class LiveConsumer(AsyncJsonWebsocketConsumer):
    """Одне з'єднання вкладки браузера: приєднується до груп свого користувача й пересилає їхні події."""

    groups_joined: list[str]
    expires_at: float

    @classmethod
    async def encode_json(cls, content: Any) -> str:
        return json.dumps(content, ensure_ascii=False)  # Ukrainian titles as text, not \\u escapes

    async def connect(self) -> None:
        protocols: list[str] = self.scope.get("subprotocols") or []
        token = protocols[1] if len(protocols) == 2 and protocols[0] == PROTOCOL else ""
        found = await database_sync_to_async(user_from_token)(token) if token else None
        if found is None:
            await self.close()
            return
        user, self.expires_at = found
        self.groups_joined = await database_sync_to_async(live.groups_for)(user)
        for group in self.groups_joined:
            await self.channel_layer.group_add(group, self.channel_name)
        await self.accept(subprotocol=PROTOCOL)
        await self.send_json({"type": "hello", "groups": self.groups_joined})

    async def disconnect(self, code: int) -> None:
        for group in getattr(self, "groups_joined", []):
            await self.channel_layer.group_discard(group, self.channel_name)

    async def receive_json(self, content: Any, **kwargs: Any) -> None:
        """Клієнт шле лише ping (перевірка, що з'єднання живе, крізь проксі з тайм-аутом простою)."""
        if await self._expired():
            return
        if isinstance(content, dict) and content.get("type") == "ping":
            await self.send_json({"type": "pong"})

    async def live_event(self, event: dict[str, Any]) -> None:
        """Подія групи (`type: live.event` у live.send) іде клієнтові як є."""
        if not await self._expired():
            await self.send_json(event["data"])

    async def _expired(self) -> bool:
        if time.time() < self.expires_at:
            return False
        await self.close(code=CLOSE_EXPIRED)
        return True
