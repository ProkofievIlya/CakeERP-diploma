"""Моделі сервісу етикеток (SQLAlchemy 2, типізовані Mapped).

* Job — одна перевірка (звірка макета з еталоном, «макет у макет», перевірка еталона, переклад, пакет).
* JobFile — файли задачі: завантажені користувачем і створені перевіркою (протокол, PDF, Word, прев'ю).
* Decision — рішення перевіряльника за розбіжністю («на макеті є» / «на макеті немає») для еталона.
* TranslationCache — переклади фраз через DeepL: та сама фраза вдруге не витрачає місячний ліміт.

Нічого не видаляється фізично: задача ховається полем deleted_at.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now() -> datetime:
    """Поточний час UTC (з часовим поясом)."""
    return datetime.now(UTC)


class JobKind:
    """Види перевірок."""

    AUDIT = "audit"  # макет ↔ еталон (Word, PDF, скан або етикетка рецептури CakeERP)
    BATCH = "batch"  # пакет пар «макет + еталон»
    LAYOUT = "layout"  # макет у макет (попіксельно)
    REFERENCE = "reference"  # перевірка еталона, порівняння двох еталонів
    TRANSLATE = "translate"  # переклад тексту макета українською

    ALL = (AUDIT, BATCH, LAYOUT, REFERENCE, TRANSLATE)


class JobStatus:
    """Стан задачі."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Job(Base):
    """Одна перевірка: вхідні параметри, стан, результат (JSON) і автор."""

    __tablename__ = "job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED, index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    stage: Mapped[str] = mapped_column(String(255), default="")
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verdict: Mapped[str] = mapped_column(String(32), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    recipe_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("job.id"), nullable=True, index=True)
    created_by_id: Mapped[int] = mapped_column(Integer, index=True)
    created_by_name: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    files: Mapped[list[JobFile]] = relationship(back_populates="job", order_by="JobFile.id")


class JobFile(Base):
    """Файл задачі. role: layout, reference, before, after, new_reference, input (пакет) або результат."""

    __tablename__ = "job_file"
    __table_args__ = (Index("ix_job_file_job_role", "job_id", "role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job.id"))
    role: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    # вміст у базі; None — файл великий і лежить на диску сервісу (path, відносно data_dir/files)
    data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    path: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    job: Mapped[Job] = relationship(back_populates="files")


class Decision(Base):
    """Рішення перевіряльника за розбіжністю: діє на всі наступні звірки з тим самим еталоном.

    action: dismiss — «на макеті є» (рядок ховається); absent — «на макеті немає» (рядок стає браком).
    Відбиток — від рядка до рішення (label_audit.decisions.issue_fingerprint), без рамки на макеті.
    """

    __tablename__ = "decision"
    __table_args__ = (UniqueConstraint("reference_sha", "fingerprint", name="uq_decision_reference_fingerprint"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference_sha: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    promoted_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    action: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(255), default="")
    source: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_by_id: Mapped[int] = mapped_column(Integer)
    created_by_name: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # «повернути рядок»: рішення не видаляється, а позначається скасованим
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TranslationCache(Base):
    """Перекладена фраза: двигун (deepl), мова оригіналу, SHA-256 фрази, сама фраза й переклад."""

    __tablename__ = "translation_cache"
    __table_args__ = (
        UniqueConstraint("engine", "source_lang", "text_hash", name="uq_translation_cache_engine_lang_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    engine: Mapped[str] = mapped_column(String(16))
    source_lang: Mapped[str] = mapped_column(String(8))
    target_lang: Mapped[str] = mapped_column(String(8), default="uk")
    text_hash: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    translated: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
