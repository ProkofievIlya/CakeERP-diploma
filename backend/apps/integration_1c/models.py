"""Моделі обміну з 1С."""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _l


class ExchangeLog(models.Model):
    """Журнал обміну з 1С: кожен імпорт (файл або HTTP), перевірка та експорт з лічильниками й помилками."""

    DIRECTIONS = {"IMPORT": _l("Завантаження з 1С"), "EXPORT": _l("Вивантаження в 1С")}
    SOURCES = {
        "FILE": _l("Файл"),
        "HTTP": _l("HTTP-сервіс 1С"),
        "SCHEDULE": _l("За розкладом"),
        "PUSH": _l("Надіслано з 1С"),
        "XLSX": _l("Файл технолога (xlsx)"),
    }
    STATUSES = {"OK": _l("Успішно"), "PARTIAL": _l("З помилками"), "DRY_RUN": _l("Перевірка"), "ERROR": _l("Помилка")}

    started_at = models.DateTimeField(_l("початок"), auto_now_add=True, db_index=True)
    finished_at = models.DateTimeField(_l("завершено"), null=True, blank=True)
    direction = models.CharField(_l("напрям"), max_length=8, choices=list(DIRECTIONS.items()))
    source = models.CharField(_l("джерело"), max_length=8, choices=list(SOURCES.items()), default="FILE")
    status = models.CharField(_l("статус"), max_length=8, choices=list(STATUSES.items()))
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_l("користувач"), null=True, blank=True, on_delete=models.SET_NULL
    )
    filename = models.CharField(_l("файл"), max_length=255, blank=True)
    package_id = models.CharField(_l("ідентифікатор пакета 1С"), max_length=64, blank=True, db_index=True)
    stats = models.JSONField(_l("лічильники"), default=dict, blank=True)
    errors = models.JSONField(_l("помилки"), default=list, blank=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name = _l("сеанс обміну з 1С")
        verbose_name_plural = _l("журнал обміну з 1С")

    def __str__(self) -> str:
        return f"{self.get_direction_display()} {self.started_at:%d.%m.%Y %H:%M} — {self.get_status_display()}"
