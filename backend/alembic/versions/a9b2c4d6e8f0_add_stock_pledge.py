"""add market.stock_pledge (v4-T6a 质押排雷数据源)

Revision ID: a9b2c4d6e8f0
Revises: f8a3c1d9e5b7
Create Date: 2026-12-03

股权质押快照表（东财 stock_gpzy_pledge_ratio_em）——只含有质押的公司，
候选不在表 = 无质押 = pass。fact_checks.pledge_ratio 检查器数据源。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9b2c4d6e8f0"
down_revision: str | None = "f8a3c1d9e5b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "stock_pledge",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ticker", sa.String(16), nullable=False, index=True),
        sa.Column("pledge_ratio", sa.Float(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True
        ),
        sa.UniqueConstraint("ticker", name="uq_stock_pledge_ticker"),
        schema="market",
    )


def downgrade() -> None:
    op.drop_table("stock_pledge", schema="market")
