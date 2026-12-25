"""refresh builtin presets after v9 backtest evidence re-adjudication

Revision ID: a9b8c7d6e5f4
Revises: d5c1a9b3e7f2
Create Date: 2026-12-25

v9 三窗口回测（v9main / v9w2015 / v9w2018）门槛 1–5 通过后重裁证据：
- 核心资产 / 高成长 由 failed 改判 neutral / verified，is_active 恢复 True；
- 金融价值 / 银行价值 / 深度价值 verified；保险价值 / 周期反转 neutral；
- 质量价值 GARP 三窗口全负 failed，保持 is_active=False。
仅幂等刷新内置种子（PRESET_EVIDENCE 在 seeds.py 中为静态元数据不入库），
不改历史 run / judgement 数据。
"""

from collections.abc import Sequence

from alembic import op
from screener.seeds import insert_builtin_seeds

# revision identifiers, used by Alembic.
revision: str = "a9b8c7d6e5f4"
down_revision: str | None = "d5c1a9b3e7f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    insert_builtin_seeds(op.get_bind())


def downgrade() -> None:
    # 种子刷新不可回滚（旧值已不在代码中）；no-op
    pass
