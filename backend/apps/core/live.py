"""Живі події через WebSockets (Django Channels): сповіщення й хід обміну з 1С без оновлення сторінки.

Сервер шле події групам каналів, а не окремим людям:

* `role.<РОЛЬ>` — сповіщення для ролі (як і `Notification.role`);
* `role.all` — суперкористувачі: бачать сповіщення всіх ролей;
* `exchange` — ті, хто має право `integration`: хід обміну з 1С.

Подію можна надіслати з будь-якого процесу (воркер gunicorn, Celery): шар каналів у Redis доставить її в той
процес, де відкрите з'єднання. Живі події — лише підказка інтерфейсу: усе, що вони повідомляють, лежить у БД
і читається звичайним API. Тому збій шару каналів ніколи не зриває запис — подія просто губиться.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import TYPE_CHECKING, Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

if TYPE_CHECKING:
    from .models import Notification, User

log = logging.getLogger(__name__)

ALL = "role.all"
EXCHANGE = "exchange"
# a progress event at most this often (seconds): 16 000 prices must not turn into 16 000 messages
PROGRESS_EVERY = 0.5


def role_group(role: str) -> str:
    """Група ролі. Імена груп Channels — лише латиниця, цифри, «-», «_», «.»."""
    return f"role.{role}"


def groups_for(user: User) -> list[str]:
    """Групи, до яких приєднується з'єднання користувача."""
    groups = [ALL] if user.is_superuser else [role_group(user.role)]
    if user.has_role_perm("integration"):
        groups.append(EXCHANGE)
    return groups


def send(groups: list[str], data: dict[str, Any]) -> None:
    """Надсилає подію групам. Помилка шару каналів (Redis недоступний) лише пишеться в журнал."""
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        for group in groups:
            async_to_sync(layer.group_send)(group, {"type": "live.event", "data": data})
    except Exception:
        log.warning("live event %s was not sent", data.get("type"), exc_info=True)


def notification(n: Notification, *, superusers: bool = True) -> None:
    """Нове сповіщення — його ролі й (якщо `superusers`) суперкористувачам, після фіксації транзакції (інакше
    клієнт прочитає список сповіщень раніше, ніж запис з'явиться в БД). Подія з копіями для кількох ролей
    надсилає суперкористувачам лише першу копію: інакше вони отримали б однакове спливне вікно на кожну роль."""
    data = {"type": "notification", "id": n.pk, "level": n.level, "title": n.title, "link": n.link}
    groups = [role_group(n.role), ALL] if superusers else [role_group(n.role)]
    transaction.on_commit(lambda: send(groups, data))


class ExchangeProgress:
    """Хід одного обміну з 1С: етап (розділ пакета), скільки рядків оброблено з усіх, і підсумок."""

    def __init__(self, source: str, *, dry_run: bool = False) -> None:
        self.run = uuid.uuid4().hex[:12]
        self.source = source
        self.dry_run = dry_run
        self._sent = 0.0
        self._stage = ""

    def step(self, stage: str, done: int, total: int) -> None:
        """Оброблено `done` рядків розділу `stage` з `total`. Новий етап і останній рядок надсилаються завжди,
        решта — не частіше ніж раз на PROGRESS_EVERY секунд."""
        now = time.monotonic()
        if stage == self._stage and done < total and now - self._sent < PROGRESS_EVERY:
            return
        self._stage, self._sent = stage, now
        send([EXCHANGE], self._event(stage=stage, done=done, total=total))

    def finish(self, log_id: int, status: str) -> None:
        """Обмін завершено: запис журналу вже в БД, клієнт оновлює журнал і прибирає індикатор."""
        data = self._event(stage="done", log_id=log_id, status=status)
        transaction.on_commit(lambda: send([EXCHANGE], data))

    def _event(self, **extra: Any) -> dict[str, Any]:
        return {"type": "exchange", "run": self.run, "source": self.source, "dry_run": self.dry_run, **extra}
