"""drop 2 redundant indexes on market.stock_prices (WP-C Stage2-⑦)

Revision ID: f6b2c8d1a4e7
Revises: d7f1a3c5e9b2
Create Date: 2026-12-15

ix_market_stock_prices_id 与主键 stock_prices_pkey (id) 逐字重复；
ix_market_stock_prices_ticker 是 uq_stock_prices_ticker_date (ticker, date) 的
左前缀——两个都是纯写放大（13.6M 行表每次 insert 多维护两棵 B-tree），
无任何查询路径用到。幂等 DROP：索引不存在时跳过（测试库 create_all 不建它们）。
根因 UUIDMixin.index=True 会给每张带该 mixin 的表都建 id 索引，全表修是另一件事。
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6b2c8d1a4e7"
down_revision: str | None = "d7f1a3c5e9b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DROP = (
    "DROP INDEX IF EXISTS market.ix_market_stock_prices_id",
    "DROP INDEX IF EXISTS market.ix_market_stock_prices_ticker",
)


def upgrade() -> None:
    for stmt in _DROP:
        op.execute(stmt)


def downgrade() -> None:
    op.create_index(
        "ix_market_stock_prices_id", "stock_prices", ["id"], unique=False, schema="market"
    )
    op.create_index(
        "ix_market_stock_prices_ticker", "stock_prices", ["ticker"], unique=False, schema="market"
    )
