"""refresh builtin seeds (red-flag fact_checks + zcfz/sy metrics)

Revision ID: d3e9a7c5b1f4
Revises: c2d8f4a6b9e1
Create Date: 2026-12-02

深度价值/质量价值预设加财务红旗检查（应收/存货增速背离、商誉/净资产），
metric_defs 增红旗明细指标（monetary_funds/accounts_receivable/inventory/
goodwill_ratio）。insert_builtin_seeds 幂等：清内置重插。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "d3e9a7c5b1f4"
down_revision: str | None = "c2d8f4a6b9e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可逆（旧版种子内容已不在代码里），no-op
    pass
