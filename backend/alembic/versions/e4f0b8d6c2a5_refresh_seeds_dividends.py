"""refresh builtin seeds (dividend metrics: dividend_yield / payout_ratio)

Revision ID: e4f0b8d6c2a5
Revises: d3e9a7c5b1f4
Create Date: 2026-12-02

股东回报指标定义入库（仅注册口径，不挂预设规则——保护 criteria_hash 连续性，
等前瞻跟踪攒够数据再决定是否入规则，见 roadmap T3）。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "e4f0b8d6c2a5"
down_revision: str | None = "d3e9a7c5b1f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可逆（旧版种子内容已不在代码里），no-op
    pass
