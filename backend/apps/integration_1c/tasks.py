"""Періодичні задачі обміну з 1С (Celery Beat)."""

from celery import shared_task
from django.conf import settings


@shared_task
def pull_from_1c() -> str:
    """Нічний імпорт з HTTP-сервісу 1С, якщо його налаштовано."""
    if not settings.ONEC_URL:
        return "skipped: ONEC_URL is not set"
    from django.utils import timezone

    from apps.core.exceptions import DomainError
    from apps.core.rbac import MATRIX
    from apps.core.services import notify

    from .services import fetch, parse, run_import

    try:
        raw, label = fetch()
    except DomainError as e:
        # stored notification: main language; once a day for the same failure
        notify(
            MATRIX["integration"], f"exchange-fetch:{timezone.localdate():%Y%m%d}", "Обмін з 1С не відбувся",
            str(e), level="DANGER", link="/integration",
        )  # fmt: skip
        raise
    data = parse(raw)
    entry = run_import(data, None, source="SCHEDULE", filename=label)
    return entry.status
