"""add source / adj_type provenance columns to market.stock_prices

Revision ID: b7e4c2a9d1f6
Revises: a9b8c7d6e5f4
Create Date: 2026-12-25

只加两列并带默认值（存量行由 PostgreSQL 默认值回填，不改历史数据）：
- source：数据来源，默认 'sina'（新浪日线/快照）
- adj_type：复权口径，默认 'raw+hfq'（不复权 close + 后复权 adjusted_close）
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e4c2a9d1f6"
down_revision: str | None = "a9b8c7d6e5f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "stock_prices",
        sa.Column("source", sa.String(16), nullable=False, server_default="sina"),
        schema="market",
    )
    op.add_column(
        "stock_prices",
        sa.Column("adj_type", sa.String(16), nullable=False, server_default="raw+hfq"),
        schema="market",
    )


def downgrade() -> None:
    op.drop_column("stock_prices", "adj_type", schema="market")
    op.drop_column("stock_prices", "source", schema="market")
