"""清理遗留 screener 表（2026-12-22）

Revision ID: e5c1f7a9b3d2
Revises: d9f1b3c5e7a2
Create Date: 2026-12-22

代码早已删除、表一直保留的 4 张 screener 遗留表：
screener.backtest_runs / portfolios / performance_snapshots / screener_rules。
升级前先跑 `tools/backup_legacy_screener_tables.py`，非空表会导出到
backups/legacy_screener_tables_YYYYMMDD.json；downgrade 不重建（数据在备份文件里）。
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5c1f7a9b3d2"
down_revision: str | None = "d9f1b3c5e7a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LEGACY_TABLES: list[str] = [
    "backtest_runs",
    "portfolios",
    "performance_snapshots",
    "screener_rules",
]


def upgrade() -> None:
    for table in _LEGACY_TABLES:
        op.execute(f'DROP TABLE IF EXISTS "screener"."{table}"')


def downgrade() -> None:
    # 遗留表不重建：数据已归档 backups/legacy_screener_tables_*.json
    pass
