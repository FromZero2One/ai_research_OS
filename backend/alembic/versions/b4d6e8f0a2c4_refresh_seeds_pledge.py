"""refresh seeds (pledge_ratio fact_check on verified presets, v4-T6a)

Revision ID: b4d6e8f0a2c4
Revises: a9b2c4d6e8f0
Create Date: 2026-12-03

深度价值 + 金融价值两套 verified 预设挂大股东质押检查（pledge_ratio），
insert_builtin_seeds 幂等：清内置重插。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "b4d6e8f0a2c4"
down_revision: str | None = "a9b2c4d6e8f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可逆（旧版种子内容已不在代码里），no-op
    pass
