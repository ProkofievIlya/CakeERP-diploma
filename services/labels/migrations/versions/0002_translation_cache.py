"""translation_cache: переклади DeepL, щоб не витрачати місячний ліміт двічі

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07 17:38:40.527808
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Застосувати зміни схеми."""
    op.create_table('translation_cache',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('engine', sa.String(length=16), nullable=False),
    sa.Column('source_lang', sa.String(length=8), nullable=False),
    sa.Column('target_lang', sa.String(length=8), nullable=False),
    sa.Column('text_hash', sa.String(length=64), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('translated', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('engine', 'source_lang', 'text_hash', name='uq_translation_cache_engine_lang_hash')
    )


def downgrade() -> None:
    """Відкотити зміни схеми."""
    op.drop_table('translation_cache')
