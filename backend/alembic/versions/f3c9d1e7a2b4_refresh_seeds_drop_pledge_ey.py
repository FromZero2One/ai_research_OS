"""refresh seeds (drop pledge_ratio + earnings_yield_spread, S1)

Revision ID: f3c9d1e7a2b4
Revises: e6d2a8b4c1f3
Create Date: 2026-12-23

质押快照链路下线、earnings_yield_spread 指标退役后，刷新内置指标与预设种子
（insert_builtin_seeds 幂等：清内置重插）。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "f3c9d1e7a2b4"
down_revision: str | None = "e6d2a8b4c1f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可逆（旧版种子内容已不在代码里），no-op
    pass
