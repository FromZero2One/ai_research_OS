"""simplify screener judgement: drop confidence + narrow active runs index

Revision ID: d5c1a9b3e7f2
Revises: c4f7a2d9e1b6
Create Date: 2026-12-24

- 删除历史遗留 `screener_judgements.confidence` 列（零 LLM 后已不写入/不读取）。
- `uq_screener_runs_active` 部分唯一索引谓词收敛为 pending / screening（移除已退役的
  judging 状态）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d5c1a9b3e7f2"
down_revision: str | None = "c4f7a2d9e1b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("screener_judgements", "confidence", schema="screener")
    op.drop_index("uq_screener_runs_active", table_name="screener_runs", schema="screener")
    op.create_index(
        "uq_screener_runs_active",
        "screener_runs",
        ["status"],
        unique=True,
        schema="screener",
        postgresql_where=sa.text("status IN ('pending', 'screening')"),
    )


def downgrade() -> None:
    op.drop_index("uq_screener_runs_active", table_name="screener_runs", schema="screener")
    op.create_index(
        "uq_screener_runs_active",
        "screener_runs",
        ["status"],
        unique=True,
        schema="screener",
        postgresql_where=sa.text("status IN ('pending', 'screening', 'judging')"),
    )
    op.add_column(
        "screener_judgements",
        sa.Column("confidence", sa.Float(), nullable=True),
        schema="screener",
    )
