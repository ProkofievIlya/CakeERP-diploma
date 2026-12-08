"""Інструменти розробника (лише DEBUG і DEV_TOOLS=1, див. config/settings.py): django-debug-toolbar і django-silk."""

from django.conf import settings
from django.http import HttpRequest


def show_toolbar(request: HttpRequest) -> bool:
    """Панель debug-toolbar: лише в режимі розробки й не для запитів API з фронтенду (JSON, панелі ніде показати)."""
    return bool(settings.DEBUG) and not request.headers.get("Authorization")
