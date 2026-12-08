"""Моделі аналітики.

`Outbox` (PostgreSQL) — транзакційна черга: зміна ціни пише подію в тій самій транзакції, тож подія існує тоді й
лише тоді, коли зміну зафіксовано. Задача Celery копіює ненадіслані події в аналітичну базу SQLite (БД 2).

`PriceEvent` і `RecipeCostSnapshot` живуть у SQLite (див. routers.AnalyticsRouter). Це відновлювана копія:
`manage.py rebuild_analytics` будує її заново з PostgreSQL, тому втрата файлу (новий том) нічого не губить.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _l


class Outbox(models.Model):
    STREAMS = {"prices": _l("Ціни закупівлі")}

    stream = models.CharField(max_length=16, choices=list(STREAMS.items()), db_index=True)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["id"]
        verbose_name = _l("подія аналітики")
        verbose_name_plural = _l("черга подій аналітики")

    def __str__(self) -> str:
        return f"{self.stream} #{self.pk}"


class PriceEvent(models.Model):
    """Остання відома версія закупівельної ціни (один рядок на ціну). `version` — id події outbox: старіша подія
    ніколи не перезапише новішу, тож повторне чи невпорядковане надсилання не псує дані."""

    price_id = models.PositiveBigIntegerField(unique=True)
    date = models.DateField(db_index=True)
    ingredient_id = models.PositiveBigIntegerField(db_index=True)
    ingredient = models.CharField(max_length=255)
    supplier = models.CharField(max_length=255, blank=True)
    price = models.DecimalField(max_digits=14, decimal_places=4)
    deleted = models.BooleanField(default=False)
    version = models.PositiveBigIntegerField(default=0)

    class Meta:
        verbose_name = _l("ціна в аналітиці")
        verbose_name_plural = _l("ціни в аналітиці")

    def __str__(self) -> str:
        return f"{self.ingredient} {self.date}: {self.price}"


class RecipeCostSnapshot(models.Model):
    """Планова собівартість 1 кг виробничої рецептури на момент `at`. Невідома собівартість — NULL, а не нуль."""

    at = models.DateTimeField(db_index=True)
    recipe_id = models.PositiveBigIntegerField()
    recipe = models.CharField(max_length=255)
    kind = models.CharField(max_length=16)
    cost_per_kg = models.DecimalField(max_digits=14, decimal_places=4, null=True)
    complete = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["recipe_id", "at"])]
        verbose_name = _l("знімок собівартості")
        verbose_name_plural = _l("знімки собівартості")

    def __str__(self) -> str:
        return f"{self.recipe} {self.at:%Y-%m-%d}: {self.cost_per_kg}"
