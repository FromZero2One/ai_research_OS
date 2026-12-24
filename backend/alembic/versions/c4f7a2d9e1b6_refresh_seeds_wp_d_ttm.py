"""refresh seeds (WP-D: TTM 口径指标 + pb 归母 bvps)

Revision ID: c4f7a2d9e1b6
Revises: b8e2f4c6d1a3
Create Date: 2026-12-24

Q6/Q11 财务口径修复后，预设 quant_rules 切到 roe_ttm / roic_ttm / fcf_yield_ttm，
pb 分母切归母每股净资产 bvps；刷新内置指标与预设种子
（insert_builtin_seeds 幂等：清内置重插）。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "c4f7a2d9e1b6"
down_revision: str | None = "b8e2f4c6d1a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可逆（旧版种子内容已不在代码里），no-op
    pass
