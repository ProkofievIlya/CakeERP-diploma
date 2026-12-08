"""Серіалізатори ядра: поточний користувач і його профіль, користувачі для адміністратора, журнал аудиту, сповіщення."""

from typing import Any

from django.apps import apps
from django.utils.translation import gettext_lazy as _l
from rest_framework import serializers

from . import avatars
from .models import AuditLog, Notification, User
from .rbac import ROLES, perms_for

_PROFILE = [
    "last_name",
    "first_name",
    "patronymic",
    "full_name",
    "email",
    "phone",
    "position",
    "language",
    "theme",
    "email_notifications",
    "avatar_url",
]


class _UserBase(serializers.ModelSerializer):
    role_name = serializers.SerializerMethodField()
    full_name = serializers.CharField(read_only=True)
    avatar_url = serializers.SerializerMethodField()

    def get_role_name(self, u: User) -> str:
        return str(ROLES.get(u.role, u.role))

    def get_avatar_url(self, u: User) -> str | None:
        return avatars.url(u)


class MeSerializer(_UserBase):
    """Поточний користувач: профіль, роль і права. PATCH змінює лише поля профілю."""

    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", *_PROFILE, "role", "role_name", "permissions", "totp_enabled"]
        read_only_fields = ["username", "role", "totp_enabled"]

    def get_permissions(self, u: User) -> list[str]:
        return perms_for("ADMIN" if u.is_superuser else u.role)


class UserSerializer(_UserBase):
    """Користувач у розділі «Користувачі» (лише для адміністратора)."""

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            *_PROFILE,
            "role",
            "role_name",
            "is_active",
            "last_login",
            "date_joined",
            "totp_enabled",
        ]
        read_only_fields = ["last_login", "date_joined", "totp_enabled"]


class UserCreateSerializer(UserSerializer):
    """Новий користувач: дані профілю, роль і початковий пароль."""

    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    class Meta(UserSerializer.Meta):
        fields = [*UserSerializer.Meta.fields, "password"]


class PasswordChangeSerializer(serializers.Serializer):
    """Зміна власного пароля."""

    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)


class PasswordSetSerializer(serializers.Serializer):
    """Новий пароль, який задає адміністратор."""

    password = serializers.CharField(write_only=True)


class GoogleLoginSerializer(serializers.Serializer):
    """ID-токен, який браузер отримав від Google Identity Services (поле `credential` відповіді Google)."""

    credential = serializers.CharField(max_length=4096)


class LogoutSerializer(serializers.Serializer):
    """Токен оновлення сеансу, який треба завершити."""

    refresh = serializers.CharField(max_length=4096)


class TokenPairSerializer(serializers.Serializer):
    """Пара JWT CakeERP."""

    access = serializers.CharField()
    refresh = serializers.CharField()


class AuthOptionsSerializer(serializers.Serializer):
    """Способи входу для сторінки входу (без секретів: Client ID Google публічний за призначенням)."""

    google_client_id = serializers.CharField(allow_null=True)
    password_reset_url = serializers.CharField()


class ClientAddressSerializer(serializers.Serializer):
    """Як сервер бачить адресу клієнта: перевірка налаштування TRUSTED_PROXIES за проксі (лише ADMIN)."""

    client_ip = serializers.CharField(help_text=_l("Адреса, за якою рахуються обмеження спроб входу"))
    remote_addr = serializers.CharField(help_text=_l("Адреса найближчого проксі (TCP)"))
    forwarded_for = serializers.CharField(help_text=_l("Заголовок X-Forwarded-For як є"))
    trusted_proxies = serializers.CharField(help_text=_l("Мережі проксі, чиї адреси пропускаються"))


AUDIT_ACTIONS = {
    "create": _l("створено"),
    "update": _l("змінено"),
    "delete": _l("видалено"),
    "post": _l("проведено"),
    "cancel": _l("скасовано проведення"),
    "approve": _l("затверджено"),
    "reject": _l("відхилено"),
    "submit": _l("надіслано на затвердження"),
    "fill": _l("заповнено"),
    "import": _l("імпортовано"),
    "lines": _l("змінено рядки"),
    "profile": _l("змінено профіль"),
    "password": _l("змінено пароль"),
    "avatar": _l("змінено аватар"),
    "activate": _l("активовано"),
    "deactivate": _l("деактивовано"),
    "google_login": _l("вхід через Google"),
    "totp_on": _l("увімкнено двофакторний вхід"),
    "totp_off": _l("вимкнено двофакторний вхід"),
    "password_reset": _l("відновлено пароль за листом"),
}


class AuditLogSerializer(serializers.ModelSerializer):
    """Запис журналу дій із людськими назвами об'єкта й дії (сирі коди лишаються для фільтрів)."""

    user: serializers.StringRelatedField = serializers.StringRelatedField()
    entity_label = serializers.SerializerMethodField()
    action_label = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = "__all__"

    def get_entity_label(self, e: AuditLog) -> str:
        try:
            model = apps.get_model(e.entity)
        except (LookupError, ValueError):
            return e.entity
        return str(model._meta.verbose_name).capitalize()

    def get_action_label(self, e: AuditLog) -> str:
        return str(AUDIT_ACTIONS.get(e.action, e.action))


class NotificationSerializer(serializers.ModelSerializer):
    is_read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ["id", "created_at", "level", "title", "body", "link", "is_read"]

    def get_is_read(self, obj: Any) -> bool:
        return getattr(obj, "is_read", False)


class TotpSetupSerializer(serializers.Serializer):
    """Дані для застосунку-автентифікатора: QR-код (SVG як data:-адреса), секрет для ручного введення."""

    secret = serializers.CharField()
    uri = serializers.CharField()
    qr = serializers.CharField(help_text="data:image/svg+xml;charset=utf-8,…")


class TotpCodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=16)


class TotpDisableSerializer(serializers.Serializer):
    password = serializers.CharField(max_length=128, style={"input_type": "password"})
