"""Вхід через JWT CakeERP.

Токен видає Django (SimpleJWT, HS256, ключ — SECRET_KEY). Сервіс сам перевіряє підпис і термін дії,
а роль і права бере з /api/me/ того самого Django (кеш на LABELS_ME_CACHE_SECONDS): так деактивований
користувач або змінена роль діють і тут, а матриця прав живе в одному місці — apps/core/rbac.py.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, Header, HTTPException, status

from .config import get_settings
from .i18n import tr

# права з apps/core/rbac.py, які потрібні сервісу
PERM_VIEW = "view"
PERM_AUDIT = "label.audit"


@dataclass(frozen=True)
class User:
    """Користувач CakeERP, від імені якого йде запит."""

    id: int
    username: str
    name: str
    role: str
    permissions: frozenset[str] = field(default_factory=frozenset)
    token: str = ""

    def can(self, perm: str) -> bool:
        return perm in self.permissions


_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LOCK = threading.Lock()


def _unauthorized(message: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail=message, headers={"WWW-Authenticate": "Bearer"})


def decode_token(token: str) -> dict[str, Any]:
    """Перевіряє підпис і термін дії токена доступу CakeERP; повертає його поля."""
    settings = get_settings()
    if not settings.jwt_secret:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail=tr("Сервіс етикеток не налаштовано: немає ключа JWT.")
        )
    try:
        claims: dict[str, Any] = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized(tr("Термін дії токена минув.")) from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized(tr("Недійсний токен.")) from exc
    if claims.get("token_type") != "access" or "user_id" not in claims:
        raise _unauthorized(tr("Недійсний токен."))
    return claims


def fetch_profile(token: str, user_id: int) -> dict[str, Any]:
    """Профіль із Django (/api/me/): роль і права. Кешується на кілька десятків секунд на користувача."""
    settings = get_settings()
    key = f"{user_id}:{token[-16:]}"
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
    try:
        response = httpx.get(
            settings.django_api.rstrip("/") + "/me/",
            headers=settings.django_headers(token),
            timeout=10,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail=tr("API CakeERP недоступне, спробуйте пізніше.")
        ) from exc
    if response.status_code in (401, 403):
        raise _unauthorized(tr("Користувача не знайдено або його вимкнено."))
    if response.status_code != 200:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail=tr("API CakeERP недоступне, спробуйте пізніше.")
        )
    profile: dict[str, Any] = response.json()
    with _LOCK:
        _CACHE[key] = (time.monotonic() + settings.me_cache_seconds, profile)
        if len(_CACHE) > 1000:
            for stale in [k for k, (until, _p) in _CACHE.items() if until <= time.monotonic()]:
                _CACHE.pop(stale, None)
    return profile


def clear_cache() -> None:
    """Скидає кеш профілів (тести)."""
    with _LOCK:
        _CACHE.clear()


def current_user(authorization: Annotated[str | None, Header()] = None) -> User:
    """Залежність FastAPI: користувач із заголовка Authorization: Bearer <токен доступу>."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise _unauthorized(tr("Потрібен вхід."))
    token = authorization.split(" ", 1)[1].strip()
    claims = decode_token(token)
    user_id = int(claims["user_id"])
    profile = fetch_profile(token, user_id)
    name = str(profile.get("full_name") or "").strip() or str(profile.get("username") or "")
    return User(
        id=user_id,
        username=str(profile.get("username") or ""),
        name=name,
        role=str(profile.get("role") or ""),
        permissions=frozenset(str(p) for p in profile.get("permissions") or []),
        token=token,
    )


def require(perm: str) -> Any:
    """Залежність «користувач із правом perm»; інакше 403."""

    def dependency(user: Annotated[User, Depends(current_user)]) -> User:
        if not user.can(perm):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=tr("Недостатньо прав."))
        return user

    return Depends(dependency)


Viewer = Annotated[User, require(PERM_VIEW)]
Auditor = Annotated[User, require(PERM_AUDIT)]
