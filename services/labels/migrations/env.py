"""Середовище Alembic: адреса бази й схема — з налаштувань сервісу (LABELS_DATABASE_URL, LABELS_DB_SCHEMA).

У PostgreSQL таблиці й журнал версій (alembic_version) лежать в окремій схемі «labels»: міграції Django
і цього сервісу не бачать одна одну, хоча база спільна.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import Connection, create_engine, text

from labels_service import models  # noqa: F401 - реєструє таблиці в Base.metadata
from labels_service.config import get_settings
from labels_service.db import Base

target_metadata = Base.metadata


def _include_name(name: str | None, type_: str, parent_names: object) -> bool:
    """Автогенерація не чіпає журнал версій: у схемі labels він виглядає як «зайва» таблиця."""
    return not (type_ == "table" and name == "alembic_version")


def _configure(connection: Connection | None = None, url: str | None = None) -> None:
    schema = get_settings().table_schema
    options: dict[str, object] = {
        "target_metadata": target_metadata,
        "compare_type": True,
        "render_as_batch": False,
        "include_name": _include_name,
    }
    if schema:
        options["version_table_schema"] = schema
    if connection is not None:
        context.configure(connection=connection, **options)  # type: ignore[arg-type]
    else:
        context.configure(url=url, literal_binds=True, **options)  # type: ignore[arg-type]


def run_migrations_offline() -> None:
    """SQL без підключення (alembic upgrade --sql)."""
    _configure(url=get_settings().database_url)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Міграції на живій базі; схема створюється, якщо її ще немає."""
    settings = get_settings()
    engine = create_engine(settings.database_url)
    schema = settings.table_schema
    with engine.connect() as connection:
        if schema:
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
            connection.commit()
            connection = connection.execution_options(schema_translate_map={None: schema})
        _configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
