"""drop market.valuation_history (orphan table, no read/write code since ratio layer removal)

Revision ID: b1c9e5a7d3f2
Revises: e9f0a1b2c3d4
Create Date: 2026-12-02

valuation_history 随比率层退役后一直无喂数/读取代码（孤儿表）。
估值分位已裁撤，死表当场删除；将来重拾时从 git 历史找回模型与建表迁移。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b1c9e5a7d3f2"
down_revision: str | None = "e9f0a1b2c3d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(
        "ix_market_valuation_history_ticker",
        table_name="valuation_history",
        schema="market",
    )
    op.drop_table("valuation_history", schema="market")


def downgrade() -> None:
    op.create_table(
        "valuation_history",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("pe", sa.Float(), nullable=True),
        sa.Column("pe_ttm", sa.Float(), nullable=True),
        sa.Column("pb", sa.Float(), nullable=True),
        sa.Column("total_mv", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("ticker", "trade_date", name="uq_valuation_ticker_date"),
        schema="market",
    )
    op.create_index(
        "ix_market_valuation_history_ticker",
        "valuation_history",
        ["ticker"],
        schema="market",
    )
