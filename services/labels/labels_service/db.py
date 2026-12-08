"""Підключення SQLAlchemy 2: рушій, фабрика сесій і залежність FastAPI.

Таблиці описано без схеми; у PostgreSQL вони лягають у схему LABELS_DB_SCHEMA (за замовчуванням «labels»)
через schema_translate_map. Так сервіс ділить базу з Django і не чіпає його таблиць.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    """Базовий клас моделей сервісу."""


@lru_cache
def get_engine() -> Engine:
    """Один рушій на процес: пул з'єднань PostgreSQL або файл SQLite."""
    settings = get_settings()
    url = settings.database_url
    kwargs: dict[str, object] = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        # FastAPI виконує синхронні обробники в пулі потоків, фонові задачі — в іншому потоці
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if settings.table_schema:
        engine = engine.execution_options(schema_translate_map={None: settings.table_schema})
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _foreign_keys(dbapi_connection: object, _record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    """Фабрика сесій; expire_on_commit=False — об'єкти лишаються читабельними після коміту."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Залежність FastAPI: сесія на запит, закривається після відповіді."""
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()
