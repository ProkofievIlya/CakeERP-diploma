"""Періодичні задачі рецептур (Celery Beat)."""

from celery import shared_task


@shared_task
def check_cost_rise_task() -> int:
    """Щогодинна перевірка росту собівартості (ціни, внесені вручну); повертає кількість виробів з ростом."""
    from .alerts import check_cost_rise

    return len(check_cost_rise())


@shared_task
def warm_drafts_review() -> int:
    """Щоночі рахує «Розбір чернеток» заново й кладе в кеш: уранці екран відкривається одразу (Celery Beat).

    Повертає кількість чернеток. Де Celery Beat немає (CELERY_EAGER=1), розбір рахується під час першого відкриття.
    """
    from .selectors import draft_review

    return len(draft_review(fresh=True))
