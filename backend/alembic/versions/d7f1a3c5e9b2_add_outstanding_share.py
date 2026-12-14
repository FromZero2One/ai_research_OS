"""add market.stock_prices.outstanding_share (WP-C 回测可信度修复)

Revision ID: d7f1a3c5e9b2
Revises: c5e7a9b1d3f5
Create Date: 2026-12-14

流通股本列：新浪日线的 outstanding_share（流通 A 股口径）。
市值口径改用「不复权 close × 当日流通股本」，替换原先「不复权 close × 2025-09
单点总股本」——既是流通市值口径，也消除用未来股本算历史市值的前视偏差。
nullable：非 A 股与历史遗留行为空。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7f1a3c5e9b2"
down_revision: str | None = "c5e7a9b1d3f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "stock_prices",
        sa.Column("outstanding_share", sa.Float(), nullable=True),
        schema="market",
    )


def downgrade() -> None:
    op.drop_column("stock_prices", "outstanding_share", schema="market")
