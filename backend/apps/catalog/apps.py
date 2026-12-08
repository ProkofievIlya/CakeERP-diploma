"""Конфігурація застосунку довідника сировини."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _l


class CatalogConfig(AppConfig):
    name = "apps.catalog"
    verbose_name = _l("Сировина і пакування")
