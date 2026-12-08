"""Конфігурація застосунку обміну з 1С."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _l


class Integration1CConfig(AppConfig):
    name = "apps.integration_1c"
    label = "integration_1c"
    verbose_name = _l("Обмін з 1С")
