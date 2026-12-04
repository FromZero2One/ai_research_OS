"""refresh seeds (earnings_yield_spread rule on verified presets, v5)

Revision ID: c5e7a9b1d3f5
Revises: b4d6e8f0a2c4
Create Date: 2026-12-04

深度价值 + 金融价值两套 verified 预设挂绝对估值锚规则
（earnings_yield_spread >= 2.0），insert_builtin_seeds 幂等：清内置重插。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "c5e7a9b1d3f5"
down_revision: str | None = "b4d6e8f0a2c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可逆（旧版种子内容已不在代码里），no-op
    pass