"""Конфігурація застосунку ядра."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _l


class CoreConfig(AppConfig):
    name = "apps.core"
    verbose_name = _l("Користувачі й журнал дій")
