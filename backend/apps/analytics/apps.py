"""Конфігурація застосунку аналітики."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _l


class AnalyticsConfig(AppConfig):
    name = "apps.analytics"
    verbose_name = _l("Аналітика")

    def ready(self) -> None:
        from . import signals  # noqa: F401  (connects receivers)
