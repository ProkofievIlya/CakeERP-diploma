"""Базові моделі: користувач з роллю й профілем, аватар, журнал аудиту, сповіщення, лічильники номерів документів."""

from typing import Any

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _l

from .rbac import ROLES


class User(AbstractUser):
    """Працівник: логін, роль у матриці прав і профіль (ПІБ, контакти, посада, мова й тема інтерфейсу)."""

    LANGUAGES = {"uk": "Українська", "en": "English"}
    THEMES = {"system": _l("Як у системі"), "light": _l("Світла"), "dark": _l("Темна")}

    role = models.CharField(_l("роль"), max_length=32, choices=list(ROLES.items()), default="VIEWER")
    patronymic = models.CharField(_l("по батькові"), max_length=150, blank=True)
    phone = models.CharField(_l("телефон"), max_length=32, blank=True)
    position = models.CharField(_l("посада"), max_length=150, blank=True)
    language = models.CharField(_l("мова інтерфейсу"), max_length=8, choices=list(LANGUAGES.items()), default="uk")
    # WARNING/DANGER notifications for the user's role are copied to the e-mail (apps.core.tasks)
    email_notifications = models.BooleanField(_l("сповіщення на email"), default=True)
    theme = models.CharField(_l("тема оформлення"), max_length=8, choices=list(THEMES.items()), default="system")
    # version of the avatar (None = no avatar): part of its signed URL, so a new picture gets a new URL
    avatar_updated_at = models.DateTimeField(null=True, blank=True, editable=False)
    # two-factor sign-in (apps.core.totp): the secret appears on setup, `totp_enabled` once a code confirmed it;
    # `totp_last_step` keeps a used code from working a second time
    totp_secret = models.CharField(max_length=64, blank=True, editable=False)
    totp_enabled = models.BooleanField(_l("двофакторний вхід"), default=False, editable=False)
    totp_last_step = models.BigIntegerField(null=True, blank=True, editable=False)

    @property
    def full_name(self) -> str:
        """ПІБ у порядку «Прізвище Ім'я По батькові»; без жодної частини — логін."""
        parts = [self.last_name, self.first_name, self.patronymic]
        return " ".join(p for p in parts if p) or self.username

    def has_role_perm(self, perm: str) -> bool:
        from .rbac import has_perm

        return self.is_superuser or has_perm(self.role, perm)


class UserAvatar(models.Model):
    """Аватар користувача в PostgreSQL: квадратний WebP 256×256 (~10–30 КБ).

    Окрема таблиця, щоб списки користувачів не тягнули байти картинки; диск контейнера ефемерний,
    тож файл у MEDIA зник би після кожного деплою.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, primary_key=True, related_name="avatar")
    data = models.BinaryField()
    content_type = models.CharField(max_length=32, default="image/webp")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _l("аватар")

    def __str__(self) -> str:
        return f"avatar:{self.user_id}"


class AliveManager(models.Manager):
    def get_queryset(self) -> models.QuerySet[Any]:
        return super().get_queryset().filter(deleted_at__isnull=True)


class BaseModel(models.Model):
    """Мітки часу + м'яке видалення: нічого не стирається, видалені рядки йдуть у кошик (CakeLab D-037)."""

    created_at = models.DateTimeField(_l("створено"), auto_now_add=True)
    updated_at = models.DateTimeField(_l("змінено"), auto_now=True)
    deleted_at = models.DateTimeField(_l("видалено"), null=True, blank=True, db_index=True)

    objects = AliveManager()
    all_objects = models.Manager()  # noqa: DJ012

    class Meta:
        abstract = True

    def soft_delete(self) -> None:
        self.deleted_at = timezone.now()
        self.save(update_fields=["deleted_at", "updated_at"])

    def restore(self) -> None:
        self.deleted_at = None
        self.save(update_fields=["deleted_at", "updated_at"])


class AuditLog(models.Model):
    at = models.DateTimeField(_l("час"), auto_now_add=True, db_index=True)
    user = models.ForeignKey(User, verbose_name=_l("користувач"), null=True, blank=True, on_delete=models.SET_NULL)
    entity = models.CharField(_l("об'єкт"), max_length=64)
    entity_id = models.BigIntegerField(_l("ідентифікатор об'єкта"), null=True)
    action = models.CharField(_l("дія"), max_length=32)
    before = models.JSONField(_l("до зміни"), null=True, blank=True)
    after = models.JSONField(_l("після зміни"), null=True, blank=True)

    class Meta:
        verbose_name = _l("запис журналу дій")
        verbose_name_plural = _l("журнал дій")
        indexes = [models.Index(fields=["entity", "entity_id"])]
        ordering = ["-at"]

    def __str__(self) -> str:
        return f"{self.entity}#{self.entity_id} {self.action}"


class Notification(models.Model):
    """Сповіщення в застосунку для ролі (партії, що спливають, погодження, від'ємна маржа...)."""

    LEVELS = {"INFO": _l("Інформація"), "WARNING": _l("Попередження"), "DANGER": _l("Важливо")}

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    role = models.CharField(max_length=32, db_index=True)
    level = models.CharField(max_length=8, choices=list(LEVELS.items()), default="INFO")
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    link = models.CharField(max_length=255, blank=True)
    # dedup key: the same event is not notified twice (e.g. "expiry:batch:42:2026-12-05")
    key = models.CharField(max_length=128, unique=True)
    read_by = models.ManyToManyField(User, blank=True, related_name="read_notifications")
    # set by tasks.email_notifications once the e-mail copy of a WARNING/DANGER notification is sent
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title


class DocumentCounter(models.Model):
    """Нумерація документів без пропусків за префіксом і роком (ПН-2026-00001)."""

    prefix = models.CharField(max_length=8)
    year = models.PositiveIntegerField()
    last = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["prefix", "year"], name="uniq_counter_prefix_year")]

    def __str__(self) -> str:
        return f"{self.prefix}-{self.year}: {self.last}"
