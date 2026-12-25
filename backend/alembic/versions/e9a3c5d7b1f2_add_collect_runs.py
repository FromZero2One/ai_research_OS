"""add core.collect_runs

Revision ID: e9a3c5d7b1f2
Revises: c4e8f2a1b9d3
Create Date: 2026-12-25

P1-2 运行态持久化：新增 ``core.collect_runs``（采集运行记录，内存仅做实时日志缓冲，
DB 为权威记录）。状态 running / success / failed / cancelled / interrupted。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9a3c5d7b1f2"
down_revision: str | None = "c4e8f2a1b9d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "collect_runs",
        sa.Column("run_id", sa.String(64), primary_key=True),
        sa.Column("task_id", sa.String(64), nullable=False),
        sa.Column("task_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("log_tail", sa.Text(), nullable=True),
        sa.Column(
            "output_truncated",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
        schema="core",
    )
    op.create_index(
        "ix_core_collect_runs_task_started",
        "collect_runs",
        ["task_id", "started_at"],
        schema="core",
    )
    op.create_index(
        "ix_core_collect_runs_started_at",
        "collect_runs",
        ["started_at"],
        schema="core",
    )
    op.create_index(
        "ix_core_collect_runs_status",
        "collect_runs",
        ["status"],
        schema="core",
    )


def downgrade() -> None:
    op.drop_index("ix_core_collect_runs_status", table_name="collect_runs", schema="core")
    op.drop_index("ix_core_collect_runs_started_at", table_name="collect_runs", schema="core")
    op.drop_index("ix_core_collect_runs_task_started", table_name="collect_runs", schema="core")
    op.drop_table("collect_runs", schema="core")
