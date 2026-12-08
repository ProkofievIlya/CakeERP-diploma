"""Сигнали Django: інвалідація кешу «Розбору чернеток», коли змінюються дані, з яких він рахується.

Розбір рахує всі чернетки разом (секунди на реальних даних), тому кешується (apps/recipes/selectors.py).
Будь-яке збереження чи видалення рецептури, версії, рядка складу, сировини, її синоніма чи ціни скидає кеш
після коміту транзакції; в одній транзакції — один раз, хоч би скільки рядків змінилось (імпорт з 1С).
Масові операції (`bulk_create`, `update`) сигналів не надсилають — там кеш скидають сервіси явно.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.db.models import Model
from django.db.models.signals import post_delete, post_save

from apps.catalog.models import Ingredient, IngredientAlias, Price
from apps.core.cache import invalidate

from .models import Recipe, RecipeAlias, RecipeLine, RecipeVersion
from .selectors import DRAFTS_CACHE

WATCHED: tuple[type[Model], ...] = (Recipe, RecipeVersion, RecipeLine, RecipeAlias, Ingredient, IngredientAlias, Price)


def invalidate_drafts() -> None:
    invalidate(DRAFTS_CACHE)


def schedule_drafts_invalidation(using: str) -> None:
    """Скидає кеш після коміту; якщо в цій транзакції скидання вже заплановано — вдруге не планує.

    Список відкладених дій (`run_on_commit`) Django сам чистить при відкаті, тож після відкату
    наступна зміна знову заплановує скидання.
    """
    conn = transaction.get_connection(using)
    if conn.in_atomic_block and any(item[1] is invalidate_drafts for item in conn.run_on_commit):
        return
    transaction.on_commit(invalidate_drafts, using=using)


def data_changed(sender: type[Model], instance: Model, using: str = "default", **kwargs: Any) -> None:
    if kwargs.get("raw"):  # loaddata: fixtures are loaded as they are, no side effects
        return
    schedule_drafts_invalidation(using)


def connect() -> None:
    """Під'єднує обробники (викликається з RecipesConfig.ready)."""
    for model in WATCHED:
        label = model._meta.label_lower
        post_save.connect(data_changed, sender=model, dispatch_uid=f"drafts_cache_save:{label}")
        post_delete.connect(data_changed, sender=model, dispatch_uid=f"drafts_cache_delete:{label}")
