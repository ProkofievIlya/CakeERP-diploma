"""Конфігурація застосунку рецептур."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _l


class RecipesConfig(AppConfig):
    name = "apps.recipes"
    verbose_name = _l("Рецептури")

    def ready(self) -> None:
        from . import signals

        signals.connect()  # cache invalidation (apps/recipes/signals.py)
