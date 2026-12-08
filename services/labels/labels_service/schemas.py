"""Pydantic-схеми відповідей і запитів API сервісу етикеток (з них FastAPI будує OpenAPI-контракт)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class JobFileOut(BaseModel):
    """Файл задачі без вмісту; завантаження — GET /jobs/{id}/files/{file_id}."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str = Field(
        description="layout, reference, before, after, input… або результат: protocol, error_sheet, report, map…"
    )
    name: str
    content_type: str
    size: int


class JobBrief(BaseModel):
    """Задача в списку: без результату."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Literal["audit", "batch", "layout", "reference", "translate"]
    status: Literal["queued", "running", "done", "failed"]
    title: str
    progress: float
    stage: str
    verdict: str = Field(description="ok, review, fail, error або порожньо")
    error: str
    recipe_id: int | None
    parent_id: int | None
    created_by_id: int
    created_by_name: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobDetail(JobBrief):
    """Задача повністю: параметри, результат (структура залежить від виду), файли, пари пакета."""

    options: dict[str, Any]
    result: dict[str, Any] | None
    files: list[JobFileOut]
    children: list[JobBrief] = []


class JobPage(BaseModel):
    """Сторінка списку задач."""

    count: int
    results: list[JobBrief]


class DecisionIn(BaseModel):
    """Рішення за рядком звірки (як у десктопному Labels).

    not_error — «це не помилка друку» (будь-який рядок, причина обов'язкова), present — «на макеті є»,
    absent — «на макеті немає», revert — повернути рядок.
    """

    action: Literal["not_error", "present", "absent", "revert"]
    reason: str = Field(default="", max_length=255)


class LayoutDecisionIn(BaseModel):
    """Рішення за місцем «макет у макет»: error — помилка, ok — не помилка, clear — скасувати рішення."""

    decision: Literal["error", "ok", "clear"]
    reason: str = Field(default="", max_length=255)


class MarksIn(BaseModel):
    """Рядки звірки з зеленою позначкою «це помилка» — для Word «Зберегти позначені»."""

    indices: list[int] = Field(default_factory=list, max_length=5000)


class RerunIn(BaseModel):
    """Що змінити в повторній перевірці: поворот макета і/або область «читати тільки тут».

    Поле, якого немає в запиті, лишається як у попередній перевірці. region = null — перевіряти весь макет.
    Область — частки (x, y, ширина, висота) уже поверненого макета.
    """

    quarter_turns: int | None = Field(default=None, ge=0, le=3)
    region: list[float] | None = Field(default=None, min_length=4, max_length=4)


class LanguageOut(BaseModel):
    """Мова, з якої є модель перекладу."""

    code: str
    name: str


class MetaOut(BaseModel):
    """Що вміє сервіс на цьому сервері."""

    version: str
    engine_ok: bool
    problems: list[str]
    translation: bool
    translation_languages: list[LanguageOut]
    translation_engine: Literal["deepl", "offline", ""] = Field(
        description="Чим перекладає сервіс: DeepL API, офлайн-моделі OPUS-MT або нічим"
    )
    translation_preparing: bool = Field(
        default=False, description="Сервер саме завантажує офлайн-моделі перекладу (кілька хвилин після оновлення)"
    )
    translation_problems: list[str] = Field(
        default_factory=list, description="Пари моделей, які сервер не зміг завантажити, з причиною"
    )
    max_upload_mb: int = Field(description="Найбільший файл; більший PDF браузер сам перетворює на зображення")
    raster_megapixels: int = Field(description="Скільки мегапікселів браузер малює з великого PDF")
    can_audit: bool


class HealthOut(BaseModel):
    """Стан сервісу для балансувальника й моніторингу."""

    status: Literal["ok", "degraded"]
    database: str
    engine: str
