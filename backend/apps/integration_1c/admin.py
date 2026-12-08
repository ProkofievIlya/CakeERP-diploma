"""Адмінка Django для обміну з 1С: журнал сеансів лише для читання.

Сеанс пише сам обмін (файл, HTTP, push з 1С, xlsx технолога); у адмінці його можна знайти й подивитися
лічильники та помилки, але не створити, не змінити й не видалити.
"""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from .models import ExchangeLog


@admin.register(ExchangeLog)
class ExchangeLogAdmin(admin.ModelAdmin):
    list_display = ("started_at", "direction", "source", "status", "user", "filename")
    list_filter = ("direction", "source", "status")
    search_fields = ("filename", "package_id", "user__username")
    date_hierarchy = "started_at"
    list_select_related = ("user",)
    readonly_fields = [f.name for f in ExchangeLog._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
