"""add market.ingest_runs and market.stock_snapshot

Revision ID: c4e8f2a1b9d3
Revises: b7e4c2a9d1f6
Create Date: 2026-12-25

P1-1 数据源解耦（迁移 2）：
- ``market.ingest_runs``：每次外部采集的审计行（来源/数据集/业务日/状态/行数/原始文件/哈希/错误）。
- ``market.stock_snapshot``：全市场快照本地表（行情日更写入，选股读取最近交易日），
  唯一约束 ``(trade_date, ticker)`` 左前缀同时覆盖按日期查询，不另建冗余索引。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e8f2a1b9d3"
down_revision: str | None = "b7e4c2a9d1f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ingest_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("dataset", sa.String(32), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("file_path", sa.String(512), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True
        ),
        schema="market",
    )
    op.create_index(
        "ix_market_ingest_runs_dataset_trade_date",
        "ingest_runs",
        ["dataset", "trade_date"],
        schema="market",
    )
    op.create_index(
        "ix_market_ingest_runs_started_at",
        "ingest_runs",
        ["started_at"],
        schema="market",
    )
    op.create_table(
        "stock_snapshot",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("name", sa.String(64), nullable=True),
        sa.Column("price", sa.Float(), nullable=True),
        sa.Column("turnover", sa.Float(), nullable=True),
        sa.Column("market_cap", sa.Float(), nullable=True),
        sa.Column("float_market_cap", sa.Float(), nullable=True),
        sa.Column("source", sa.String(16), nullable=False, server_default="sina"),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True
        ),
        sa.UniqueConstraint("trade_date", "ticker", name="uq_market_stock_snapshot_date_ticker"),
        schema="market",
    )


def downgrade() -> None:
    op.drop_table("stock_snapshot", schema="market")
    op.drop_index("ix_market_ingest_runs_started_at", table_name="ingest_runs", schema="market")
    op.drop_index(
        "ix_market_ingest_runs_dataset_trade_date", table_name="ingest_runs", schema="market"
    )
    op.drop_table("ingest_runs", schema="market")
