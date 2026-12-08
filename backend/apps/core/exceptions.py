"""Доменні помилки: сервіси кидають їх, не залежачи від DRF; API перетворює їх на 400."""

from typing import Any

from rest_framework.response import Response
from rest_framework.views import exception_handler


class DomainError(Exception):
    """Порушено бізнес-правило. `field` вказує UI на поле з помилкою, якщо воно є; `status` — HTTP-код
    (400 за замовчуванням; 401/503 — для обміну з 1С, де клієнт — не користувач, а програма)."""

    def __init__(self, message: str, field: str | None = None, details: list[str] | None = None, status: int = 400):
        super().__init__(message)
        self.message = message
        self.field = field
        self.details = details or []
        self.status = status


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    if isinstance(exc, DomainError):
        body: dict[str, Any] = {"detail": exc.message}
        if exc.field:
            body[exc.field] = [exc.message]
        if exc.details:
            body["issues"] = exc.details
        return Response(body, status=exc.status)
    return exception_handler(exc, context)
