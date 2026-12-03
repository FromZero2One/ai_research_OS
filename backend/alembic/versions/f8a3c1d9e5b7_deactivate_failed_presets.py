"""deactivate backtest-failed builtin presets (v4-T5 价值观纪律)

Revision ID: f8a3c1d9e5b7
Revises: e4f0b8d6c2a5
Create Date: 2026-12-03

核心资产/高成长/质量价值GARP 三套预设 5 年回测证伪（分别跑输基准
-10.36%/-2.34%/-19.05%），is_active 置 False——前端灰态可见但不可选，
trigger_run 服务端拦截。恢复验证需手动改库。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "f8a3c1d9e5b7"
down_revision: str | None = "e4f0b8d6c2a5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可逆（旧版种子内容已不在代码里），no-op
    pass
