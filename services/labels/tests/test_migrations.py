"""Міграції Alembic: застосовуються на порожню базу й збігаються з моделями (нічого не забули)."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from labels_service.config import get_settings

ROOT = Path(__file__).resolve().parent.parent


def test_upgrade_head_and_models_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'migrated.sqlite3'}"
    monkeypatch.setenv("LABELS_DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        config = Config(str(ROOT / "alembic.ini"))
        command.upgrade(config, "head")
        tables = set(inspect(create_engine(url)).get_table_names())
        assert {"job", "job_file", "decision", "alembic_version"} <= tables
        command.check(config)  # autogenerate не бачить різниці між міграціями й моделями
        command.downgrade(config, "base")
        assert set(inspect(create_engine(url)).get_table_names()) == {"alembic_version"}
    finally:
        get_settings.cache_clear()
