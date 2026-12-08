"""Фонові задачі ядра: розсилання важливих сповіщень на email, листи, фото з Google-акаунта."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from celery import shared_task
from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.utils import timezone

from .models import Notification, User

log = logging.getLogger(__name__)
EMAIL_LEVELS = ("WARNING", "DANGER")
BATCH = 100
MAX_AGE = timedelta(days=2)  # older notifications are no longer news: they stay in the app only


class MailServerDown(Exception):
    """Жодного листа сповіщення не вдалося надіслати через помилку з'єднання: варто повторити пізніше."""


def _claim(pk: int) -> Notification | None:
    """Позначає сповіщення надісланим у короткій транзакції; None, якщо його вже взяв інший воркер.

    Позначка ставиться до надсилання, а блокування не тримається під час розмови з поштовим сервером:
    повтор задачі не надішле лист двічі, а «прочитати сповіщення» не чекає на SMTP.
    """
    with transaction.atomic():
        n = (
            Notification.objects.select_for_update(skip_locked=True, no_key=True)
            .filter(pk=pk, emailed_at__isnull=True)
            .first()
        )
        if n is not None:
            n.emailed_at = timezone.now()
            n.save(update_fields=["emailed_at"])
        return n


def _send(n: Notification, connection: Any) -> int:
    """Окремий лист кожному читачеві ролі (колеги не бачать адрес одне одного). Повертає кількість надісланих.

    Помилка однієї адреси не зупиняє решту. MailServerDown — лише коли не пішов жоден лист і причина в з'єднанні.
    """
    to = list(
        User.objects.filter(role=n.role, is_active=True, email_notifications=True)
        .exclude(email="")
        .values_list("email", flat=True)
    )
    link = f"\n\n{settings.SITE_URL.rstrip('/')}{n.link}" if n.link and settings.SITE_URL else ""
    # stored texts are Ukrainian (the main language), whatever language each reader uses in the UI
    subject = "CakeERP: " + " ".join(n.title.split())  # a subject must not contain line breaks
    body = f"{n.body}{link}".strip() or n.title
    sent = 0
    down: OSError | None = None
    for addr in to:
        try:
            sent += EmailMessage(subject, body, None, [addr], connection=connection).send()
        except OSError as e:  # includes every SMTPException
            down = e
            log.warning("email_notifications: notification %s was not sent to one reader (%s)", n.pk, e)
        except Exception:
            log.exception("email_notifications: notification %s cannot be sent", n.pk)
    if to and not sent and down is not None:
        raise MailServerDown(str(down)) from down
    return sent


@shared_task(bind=True, max_retries=3, default_retry_delay=300)
def email_notifications(self: Any) -> int:
    """Надсилає на email попередження й важливі сповіщення користувачам потрібної ролі. Повертає кількість листів.

    Беруться лише свіжі сповіщення (MAX_AGE). Кожне спершу позначається надісланим (`_claim`), потім розсилається.
    Якщо поштовий сервер недоступний (не пішов жоден лист), позначка знімається, а задача повторюється;
    якщо частина адрес не прийняла лист, решта його отримала, і сповіщення вдруге не розсилається.
    """
    ids = list(
        Notification.objects.filter(
            level__in=EMAIL_LEVELS, emailed_at__isnull=True, created_at__gte=timezone.now() - MAX_AGE
        )
        .order_by("created_at")
        .values_list("pk", flat=True)[:BATCH]
    )
    if not ids:
        return 0
    sent = 0
    connection = get_connection()
    for pk in ids:
        n = _claim(pk)
        if n is None:
            continue
        try:
            sent += _send(n, connection)
        except MailServerDown as e:
            Notification.objects.filter(pk=pk).update(emailed_at=None)
            log.warning("email_notifications: mail server unavailable (%s)", e)
            raise self.retry(exc=e) from e
    return sent


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_email(self: Any, subject: str, body: str, to: list[str]) -> int:
    """Один лист у фоні (відновлення пароля, apps/core/forms.py): сторінка не чекає на поштовий сервер.
    Помилка з'єднання — повтор через хвилину, до трьох разів."""
    try:
        return EmailMessage(subject, body, None, to).send()
    except OSError as e:  # includes every SMTPException
        log.warning("send_email: mail server unavailable (%s)", e)
        raise self.retry(exc=e) from e


@shared_task
def google_avatar(user_id: int, picture: str) -> bool:
    """Фото з Google-акаунта стає аватаром, якщо власного ще немає. Будь-яка помилка — лишаються ініціали."""
    from . import google, services
    from .exceptions import DomainError

    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None or not google.wants_picture(user):
        return False
    raw = google.download_picture(picture)
    if raw is None:
        return False
    try:
        services.set_avatar(user, user, raw)
    except DomainError as e:
        log.warning("google_avatar: picture rejected (%s)", e)
        return False
    return True


@shared_task
def flush_expired_tokens() -> None:
    """Видаляє з бази прострочені токени оновлення (і їх записи в чорному списку): кожен вхід і кожне оновлення
    токена додає рядок, а після 7 днів він уже нічого не означає."""
    from django.core.management import call_command

    call_command("flushexpiredtokens")
