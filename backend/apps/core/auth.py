"""Вхід за JWT: повідомлення про помилку українською (у simplejwt є лише переклад uk_UA, а мова проєкту — uk)
і оновлення токена, яке не переживає зміну пароля.

Токени оновлення одноразові (ROTATE_REFRESH_TOKENS + BLACKLIST_AFTER_ROTATION): кожне оновлення дає новий, а старий
потрапляє в чорний список; «Вийти» (`logout`) заносить туди поточний.

Токен несе відбиток пароля (SIMPLE_JWT `CHECK_REVOKE_TOKEN`): новий пароль робить недійсними всі видані раніше
токени. Запити з токеном доступу перевіряє сам simplejwt, а оновлення — `RefreshSerializer`: інакше старий токен
оновлення ще 7 днів видавав би нові токени доступу, які вже ні до чого не підходять.
"""

import contextlib
from typing import Any

from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _l
from drf_spectacular.contrib.rest_framework_simplejwt import TokenObtainPairSerializerExtension
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import AuthenticationFailed, TokenError
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.utils import get_md5_hash_password


class LoginSerializer(TokenObtainPairSerializer):
    """Пара токенів за логіном і паролем із перекладеним повідомленням про невдалий вхід.

    Користувачу з двофакторним входом потрібен ще й `otp` — код із застосунку-автентифікатора. Без коду чи з хибним
    кодом — 400 з помилкою поля `otp` (пароль уже перевірено), фронтенд показує поле коду. Спроби коду рахує
    той самий ліміт входу з однієї адреси, що й паролі.
    """

    default_error_messages = {"no_active_account": _l("Невірний логін або пароль.")}
    otp = serializers.CharField(required=False, allow_blank=True, max_length=16, write_only=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, str]:
        from .services import totp_check

        data: dict[str, str] = super().validate(attrs)
        user = self.user
        if user is not None and user.totp_enabled:
            code = attrs.get("otp") or ""
            if not code:
                raise serializers.ValidationError({"otp": [_l("Введіть код із застосунку-автентифікатора.")]})
            if not totp_check(user, code):
                raise serializers.ValidationError(
                    {"otp": [_l("Код не підходить або вже використаний. Введіть свіжий код.")]}
                )
        return data


class LoginSerializerExtension(TokenObtainPairSerializerExtension):
    """OpenAPI: схема як у стандартного TokenObtainPair (запит username/password, відповідь access/refresh)."""

    target_class = "apps.core.auth.LoginSerializer"

    def get_name(self, auto_schema: object, direction: str) -> str:
        return "TokenObtainPair"  # spectacular adds the "Request" suffix for the request body


class RefreshSerializer(TokenRefreshSerializer):
    """Оновлення токена доступу: відмова, якщо після видачі токена оновлення пароль змінено або користувача немає."""

    default_error_messages = {"no_active_account": _l("Сеанс завершено: увійдіть знову.")}

    def validate(self, attrs: dict[str, Any]) -> dict[str, str]:
        refresh = RefreshToken(attrs["refresh"])
        user_id = refresh.payload.get(api_settings.USER_ID_CLAIM)
        user = get_user_model().objects.filter(pk=user_id).first() if user_id else None
        claim = refresh.payload.get(api_settings.REVOKE_TOKEN_CLAIM)
        if user is None or claim != get_md5_hash_password(user.password):
            raise AuthenticationFailed(str(self.error_messages["no_active_account"]), "no_active_account")
        data: dict[str, str] = super().validate(attrs)
        return data


def token_pair(user: Any) -> dict[str, str]:
    """Нова пара JWT для користувача (після зміни власного пароля старі токени вже недійсні)."""
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def revoke_refresh(raw: str) -> None:
    """Заносить токен оновлення в чорний список (вихід). Недійсний чи вже відкликаний токен — нічого не робить:
    вихід має завершуватися завжди."""
    with contextlib.suppress(TokenError):
        RefreshToken(raw).blacklist()  # type: ignore[arg-type]  # simplejwt stubs: Token, actually str
