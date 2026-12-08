"""Налаштування сервісу зі змінних оточення (префікс LABELS_, Pydantic Settings)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Усі налаштування в одному місці; значення за замовчуванням — для локального запуску й тестів."""

    model_config = SettingsConfigDict(env_prefix="LABELS_", extra="ignore")

    # postgresql://… (docker compose) або sqlite:///… (тести, запуск без PostgreSQL)
    database_url: str = "sqlite:///./labels.sqlite3"
    # окрема схема в спільній базі CakeERP; для SQLite — порожньо
    db_schema: str = ""
    # підпис JWT CakeERP: той самий ключ, що й у Django (SIMPLE_JWT підписує SECRET_KEY)
    jwt_secret: str = Field(default_factory=lambda: os.environ.get("DJANGO_SECRET_KEY", ""))
    jwt_algorithm: str = "HS256"
    # API Django: профіль і права користувача (/me/), етикетка рецептури (/recipes/<id>/label/)
    django_api: str = "http://localhost:8000/api"
    # заголовок Host для внутрішньої адреси Django (http://backend:8000): Django завжди пускає «localhost»
    django_host: str = ""
    me_cache_seconds: int = 60
    # DeepL API (Free чи Pro): з ключем переклад працює без офлайн-моделей (зокрема на малому сервері)
    deepl_api_key: str = Field(default="", validation_alias=AliasChoices("LABELS_DEEPL_API_KEY", "DEEPL_API_KEY"))
    # тимчасові файли задач і кеш читання рушія
    data_dir: Path = Path("./labels-data")
    # найбільший файл, МБ: на сервері з малою пам'яттю менше — більший PDF браузер сам раструє в зображення
    max_upload_mb: int = 300
    # скільки мегапікселів (усі сторінки разом) браузер малює з великого PDF; на сервері з малою пам'яттю менше
    raster_megapixels: int = 60
    # вхідні файли до стількох МБ зберігаються в PostgreSQL, більші — лише на диску сервісу (data_dir/files)
    keep_in_db_mb: int = 20
    # задачі розпізнавання паралельно (кожна — кілька сотень МБ пам'яті)
    workers: int = 1
    # тести: задача виконується одразу в запиті, без фонового потоку
    inline_jobs: bool = False
    # макет для перегляду в браузері: найбільша сторона, пікселів. Дрібний шрифт етикетки (склад, дати)
    # має читатися при збільшенні, тому майже повна роздільність розпізнавання (16 Мп ≈ 4900 px)
    preview_side: int = 6000

    @field_validator("database_url")
    @classmethod
    def _driver(cls, value: str) -> str:
        """Хостинги й docker compose дають postgres://…; SQLAlchemy потрібен драйвер psycopg 3."""
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @property
    def table_schema(self) -> str | None:
        """Схема таблиць або None (SQLite схем не має)."""
        if self.database_url.startswith("sqlite"):
            return None
        return self.db_schema or None

    def django_headers(self, token: str) -> dict[str, str]:
        """Заголовки запиту до API Django від імені користувача."""
        headers = {"Authorization": f"Bearer {token}", "Accept-Language": "uk"}
        if self.django_host:
            headers["Host"] = self.django_host
        return headers

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def keep_in_db_bytes(self) -> int:
        return self.keep_in_db_mb * 1024 * 1024

    @property
    def files_dir(self) -> Path:
        """Великі вхідні файли (не в базі) і щойно завантажені, ще не розібрані."""
        return self.data_dir / "files"


@lru_cache
def get_settings() -> Settings:
    """Налаштування читаються один раз на процес."""
    return Settings()
