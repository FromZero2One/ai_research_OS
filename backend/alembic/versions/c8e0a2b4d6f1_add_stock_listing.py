"""add market.stock_listing (listing/delist dates)

Revision ID: c8e0a2b4d6f1
Revises: b7d9f1a3c5e8
Create Date: 2026-12-16

回测上市年限过滤（次新股排除）需要真实上市日期。数据源：沪深交易所名录
（akshare stock_info_sh_name_code / stock_info_sz_name_code / *_delist），
由 tools/ingest_listing_dates.py 采集。ticker 为自然主键。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8e0a2b4d6f1"
down_revision: str | None = "b7d9f1a3c5e8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "stock_listing",
        sa.Column("ticker", sa.String(length=16), nullable=False),
        sa.Column("list_date", sa.Date(), nullable=True),
        sa.Column("delist_date", sa.Date(), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("ticker"),
        schema="market",
    )


def downgrade() -> None:
    op.drop_table("stock_listing", schema="market")
