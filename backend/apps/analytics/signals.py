"""Історія цін іде в аналітику при кожному збереженні (створення, зміна, м'яке видалення) через outbox."""

from typing import Any

from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.catalog.models import Price

from .events import emit, price_row


@receiver(post_save, sender=Price, dispatch_uid="analytics_price_event")
def price_saved(sender: type[Price], instance: Price, **kwargs: Any) -> None:
    emit("prices", [price_row(instance)])
