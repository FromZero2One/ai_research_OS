"""market constraints + indexes (S3 A1/A4)

Revision ID: b8e2f4c6d1a3
Revises: f3c9d1e7a2b4
Create Date: 2026-12-23

- 清理 market.financial_metrics / market.data_freshness 历史重复行，再加唯一约束，
  使批量 upsert 可以走 INSERT ... ON CONFLICT（不再靠先查后插）。
- 新增 market.stock_prices(date) 索引（日更按日期过滤 / 回测区间取价）。
- 新增 market.financial_metrics(fiscal_year, fiscal_period) 组合索引（回测按报告期取数）。
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8e2f4c6d1a3"
down_revision: str | None = "f3c9d1e7a2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEDUPE_FINANCIAL_METRICS = """
DELETE FROM market.financial_metrics a
USING market.financial_metrics b
WHERE a.ctid < b.ctid
  AND a.ticker = b.ticker
  AND a.fiscal_year = b.fiscal_year
  AND a.fiscal_period = b.fiscal_period
  AND a.metric_name = b.metric_name
"""

_DEDUPE_DATA_FRESHNESS = """
DELETE FROM market.data_freshness a
USING market.data_freshness b
WHERE a.ticker = b.ticker
  AND a.data_type = b.data_type
  AND (
      a.checked_at < b.checked_at
      OR (a.checked_at = b.checked_at AND a.ctid < b.ctid)
  )
"""


def upgrade() -> None:
    op.execute(_DEDUPE_FINANCIAL_METRICS)
    op.execute(_DEDUPE_DATA_FRESHNESS)

    op.create_unique_constraint(
        "uq_financial_metrics_ticker_year_period_metric",
        "financial_metrics",
        ["ticker", "fiscal_year", "fiscal_period", "metric_name"],
        schema="market",
    )
    op.create_index(
        "ix_market_financial_metrics_year_period",
        "financial_metrics",
        ["fiscal_year", "fiscal_period"],
        schema="market",
    )
    op.create_unique_constraint(
        "uq_data_freshness_ticker_data_type",
        "data_freshness",
        ["ticker", "data_type"],
        schema="market",
    )
    op.create_index(
        "ix_market_stock_prices_date",
        "stock_prices",
        ["date"],
        schema="market",
    )


def downgrade() -> None:
    op.drop_index("ix_market_stock_prices_date", table_name="stock_prices", schema="market")
    op.drop_constraint(
        "uq_data_freshness_ticker_data_type", "data_freshness", type_="unique", schema="market"
    )
    op.drop_index(
        "ix_market_financial_metrics_year_period",
        table_name="financial_metrics",
        schema="market",
    )
    op.drop_constraint(
        "uq_financial_metrics_ticker_year_period_metric",
        "financial_metrics",
        type_="unique",
        schema="market",
    )
