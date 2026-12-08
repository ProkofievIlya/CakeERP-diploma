"""Конфігурація застосунку проробок."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _l


class TrialsConfig(AppConfig):
    name = "apps.trials"
    verbose_name = _l("Проробки")
