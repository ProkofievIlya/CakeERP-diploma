"""Вхід через Google (OAuth 2.0 / OpenID Connect): перевірка ID-токена, який браузер отримав від Google.

Потік: кнопка Google Identity Services на сторінці входу → Google повертає браузеру ID-токен (JWT, підписаний
ключем Google RS256) → браузер шле його на `POST /api/auth/google/` → сервер перевіряє підпис за відкритими
ключами Google, отримувача (`aud` = наш GOOGLE_CLIENT_ID), видавця, строк дії й підтверджену пошту → шукає
активного користувача з цією поштою → видає звичайну пару JWT CakeERP. Нових користувачів так не створюємо:
обліковий запис і роль дає адміністратор (docs/DEPLOY.md, «Вхід через Google»).

Фото з Google-акаунта (claim `picture`) стає аватаром один раз — коли власного фото ще не було ніколи.
Завантажене чи прибране вручну фото Google не перезаписує (у журналі аудиту вже є дія `avatar`).
"""

from __future__ import annotations

import logging
import re
import urllib.request
from typing import Any
from urllib.parse import urlsplit

import jwt
from django.conf import settings
from django.contrib.auth.models import update_last_login
from django.db import transaction
from django.utils.translation import gettext as _
from rest_framework_simplejwt.tokens import RefreshToken

from .audit import log
from .avatars import MAX_BYTES
from .exceptions import DomainError
from .models import AuditLog, User

logger = logging.getLogger(__name__)
CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
_jwks: jwt.PyJWKClient | None = None
PICTURE_HOST = ".googleusercontent.com"
_SIZE_SUFFIX = re.compile(r"=s\d+(-c)?$")


def _keys() -> jwt.PyJWKClient:
    """Клієнт відкритих ключів Google: ключі кешуються на годину (Google змінює їх раз на кілька днів)."""
    global _jwks
    if _jwks is None:
        _jwks = jwt.PyJWKClient(CERTS_URL, cache_keys=True, lifespan=3600, timeout=10)
    return _jwks


def verify(credential: str) -> dict[str, Any]:
    """Перевіряє ID-токен Google і повертає його дані (claims). Будь-яка невідповідність — DomainError 401."""
    client_id = settings.GOOGLE_CLIENT_ID
    if not client_id:
        raise DomainError(_("Вхід через Google не налаштовано."), status=503)
    try:
        key = _keys().get_signing_key_from_jwt(credential).key
        claims: dict[str, Any] = jwt.decode(
            credential,
            key,
            algorithms=["RS256"],
            audience=client_id,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=30,
        )
    except jwt.PyJWKClientConnectionError as e:
        raise DomainError(_("Google зараз недоступний. Спробуйте пізніше."), status=503) from e
    except jwt.PyJWTError as e:
        raise DomainError(_("Google не підтвердив вхід. Спробуйте ще раз."), status=401) from e
    if claims.get("iss") not in ISSUERS:
        raise DomainError(_("Google не підтвердив вхід. Спробуйте ще раз."), status=401)
    if not claims.get("email") or claims.get("email_verified") is not True:
        raise DomainError(_("Пошту в обліковому записі Google не підтверджено."), status=401)
    return claims


def sign_in(credential: str) -> dict[str, str]:
    """Вхід за ID-токеном Google: пара JWT для наявного активного користувача з тією самою поштою."""
    claims = verify(credential)
    email = str(claims["email"]).strip()
    users = list(User.objects.filter(email__iexact=email, is_active=True)[:2])
    if not users:
        raise DomainError(
            _("Користувача з поштою {email} немає. Попросіть адміністратора вказати її у вашому профілі.").format(
                email=email
            ),
            status=403,
        )
    if len(users) > 1:
        raise DomainError(
            _("Пошту {email} вказано в кількох користувачів. Зверніться до адміністратора.").format(email=email),
            status=403,
        )
    user = users[0]
    if user.totp_enabled:  # Google confirms the e-mail, not the second factor
        raise DomainError(
            _("Увімкнено двофакторний вхід: увійдіть логіном, паролем і кодом із застосунку-автентифікатора."),
            status=403,
        )
    refresh = RefreshToken.for_user(user)
    update_last_login(User, user)
    log(user, user, "google_login")
    picture = claims.get("picture")
    if isinstance(picture, str) and wants_picture(user):
        transaction.on_commit(lambda: _queue_picture(user.pk, picture))
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def wants_picture(user: User) -> bool:
    """Чи брати фото з Google: аватара немає і користувач ніколи не змінював його сам."""
    if user.avatar_updated_at is not None:
        return False
    return not AuditLog.objects.filter(entity="core.user", entity_id=user.pk, action="avatar").exists()


def _queue_picture(user_id: int, picture: str) -> None:
    """Ставить завантаження фото у фон; недоступна черга не заважає входу."""
    from .tasks import google_avatar

    try:
        google_avatar.delay(user_id, picture)
    except Exception:  # a broker outage must not break the sign-in
        logger.warning("google_avatar: could not queue the task", exc_info=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Без переходів за редиректами: фото беремо лише з перевіреного хоста Google."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def picture_url(picture: str) -> str | None:
    """Посилання на фото 256×256 або None, якщо це не https-адреса фото Google (захист від SSRF)."""
    parts = urlsplit(picture)
    host = parts.hostname or ""
    if parts.scheme != "https" or not host.endswith(PICTURE_HOST) or parts.port not in (None, 443):
        return None
    return _SIZE_SUFFIX.sub("", picture) + "=s256-c"


def download_picture(picture: str) -> bytes | None:
    """Завантажує фото з Google (до 5 МБ, 5 с) або повертає None — тоді лишаються ініціали."""
    url = picture_url(picture)
    if url is None:
        return None
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CakeERP"})  # noqa: S310 - https only, checked above
        with opener.open(req, timeout=5) as r:
            if r.status != 200:
                return None
            data: bytes = r.read(MAX_BYTES + 1)
    except OSError:
        logger.warning("google_avatar: download failed", exc_info=True)
        return None
    return data if 0 < len(data) <= MAX_BYTES else None
