"""Кеш (Redis у production, пам'ять процесу локально) з інвалідацією за версією.

Ключ містить номер версії «простору»: щоб скинути всі значення простору, досить збільшити версію
(`invalidate`), а старі ключі самі зникнуть за TTL. Так не треба знати й перелічувати кожен ключ.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

from django.core.cache import cache

_MISSING = object()


def _version(space: str) -> int:
    v = cache.get(f"ver:{space}")
    if v is None:
        cache.add(f"ver:{space}", 1, None)
        v = cache.get(f"ver:{space}", 1)
    return int(v)


def make_key(space: str, *parts: Any) -> str:
    """Ключ у просторі: довільні частини (параметри запиту, мова) згортаються в короткий хеш."""
    raw = "|".join(str(p) for p in parts)
    return f"{space}:v{_version(space)}:{hashlib.sha256(raw.encode()).hexdigest()[:24]}"


def cached[T](space: str, parts: tuple[Any, ...], ttl: int, compute: Callable[[], T]) -> T:
    """Значення з кешу або `compute()`; помилка в `compute` не кешується."""
    key = make_key(space, *parts)
    hit = cache.get(key, _MISSING)
    if hit is not _MISSING:
        return hit  # type: ignore[no-any-return]
    value = compute()
    cache.set(key, value, ttl)
    return value


def invalidate(space: str) -> None:
    """Скидає весь простір: наступні читання не побачать старих значень."""
    _version(space)
    try:
        cache.incr(f"ver:{space}")
    except ValueError:  # the version key expired between the two calls
        cache.set(f"ver:{space}", 1, None)
