"""add screener.run_outcomes (recommendation forward-tracking)

Revision ID: c2d8f4a6b9e1
Revises: b1c9e5a7d3f2
Create Date: 2026-12-02

前瞻跟踪：推荐/候选股在 run 完成后 1/3/6 个月的收益落库，
收益口径与回测一致（前复权隐含分红、停牌冻结、退市实记）。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2d8f4a6b9e1"
down_revision: str | None = "b1c9e5a7d3f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "run_outcomes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("screener.screener_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ticker", sa.String(16), nullable=False),
        sa.Column("name", sa.String(256), nullable=False, server_default=""),
        sa.Column("horizon", sa.String(8), nullable=False),
        sa.Column("days_covered", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ret", sa.Float(), nullable=True),
        sa.Column("benchmark_ret", sa.Float(), nullable=True),
        sa.Column("excess", sa.Float(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="normal"),
        sa.Column("computed_at", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "run_id", "ticker", "horizon", name="uq_run_outcomes_run_ticker_horizon"
        ),
        schema="screener",
    )
    op.create_index(
        "ix_screener_run_outcomes_run_id", "run_outcomes", ["run_id"], schema="screener"
    )
    op.create_index(
        "ix_screener_run_outcomes_ticker", "run_outcomes", ["ticker"], schema="screener"
    )
    op.create_index(
        "ix_screener_run_outcomes_horizon", "run_outcomes", ["horizon"], schema="screener"
    )


def downgrade() -> None:
    op.drop_index("ix_screener_run_outcomes_horizon", table_name="run_outcomes", schema="screener")
    op.drop_index("ix_screener_run_outcomes_ticker", table_name="run_outcomes", schema="screener")
    op.drop_index("ix_screener_run_outcomes_run_id", table_name="run_outcomes", schema="screener")
    op.drop_table("run_outcomes", schema="screener")
