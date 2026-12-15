"""待办⑦回归 — stock_prices 冗余索引删除后的口径锁定。

ix_market_stock_prices_id（与主键重复）与 ix_market_stock_prices_ticker
（uq_stock_prices_ticker_date 左前缀）于 2026-12-15 删除（迁移 f6b2c8d1a4e7）。
这里锁两件事：模型层不再声明这两个索引、重建工具的索引字典与生产表一致——
防止下次重灌或有人改模型时把写放大引回来。
"""

from __future__ import annotations

from market.models import StockPrice
from screener.price_staging import INDEX_DDL, STAGING_TO_CANONICAL


def test_stock_price_model_has_no_redundant_indexes():
    """ticker 列不应有单列索引声明；id 上的 index=True 是 UUIDMixin 全表问题（另案）。"""
    ticker_col = StockPrice.__table__.columns["ticker"]
    assert ticker_col.index is not True, "ticker 单列索引已删，不要改回来"

    index_names = {ix.name for ix in StockPrice.__table__.indexes}
    assert "ix_market_stock_prices_ticker" not in index_names, (
        "ticker 单列索引已删（unique 左前缀已覆盖），不要改回来"
    )
    # ix_market_stock_prices_id 仍由 UUIDMixin.index=True 声明产生——全表性问题，
    # 不在⑦范围（生产库已通过迁移 f6b2c8d1a4e7 删除，声明层的全表清理另案）。
    # 测试库 create_all 会照声明建出它，只断言不波及 ticker/date 这两个有用索引。


def test_staging_index_sets_match_production():
    """重建工具只建生产表实际拥有的两个索引（主键 + ticker/date 唯一）。"""
    assert set(STAGING_TO_CANONICAL.values()) == {
        "stock_prices_pkey",
        "uq_stock_prices_ticker_date",
    }
    assert set(INDEX_DDL) == {
        "stg_uq_stock_prices_ticker_date",
        "stg_pkey_stock_prices",
    }
    assert len(STAGING_TO_CANONICAL) == len(INDEX_DDL) == 2
