"""add market.stock_industry_history (SW industry classification history)

Revision ID: d9f1b3c5e7a2
Revises: c8e0a2b4d6f1
Create Date: 2026-12-16

回测行业分类历史化（消除前视）：申万宏源行业分类变动历史（计入日期 → 行业代码），
由 tools/ingest_industry_history.py 采集；行业代码→一级行业名称由现有 stock_industry 反推。
复合主键 (ticker, start_date)。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d9f1b3c5e7a2"
down_revision: str | None = "c8e0a2b4d6f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "stock_industry_history",
        sa.Column("ticker", sa.String(length=16), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("industry_code", sa.String(length=16), nullable=False),
        sa.Column("industry_name", sa.String(length=64), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("ticker", "start_date"),
        schema="market",
    )


def downgrade() -> None:
    op.drop_table("stock_industry_history", schema="market")
