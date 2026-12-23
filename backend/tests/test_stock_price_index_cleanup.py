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
    # ix_market_stock_prices_id 已随 UUIDMixin 去 index=True + 迁移 b7d9f1a3c5e8 清理。


def test_staging_index_sets_match_production():
    """重建工具建生产表实际拥有的三个索引（主键 + ticker/date 唯一 + date 单列）。"""
    assert set(STAGING_TO_CANONICAL.values()) == {
        "stock_prices_pkey",
        "uq_stock_prices_ticker_date",
        "ix_market_stock_prices_date",
    }
    assert set(INDEX_DDL) == {
        "stg_uq_stock_prices_ticker_date",
        "stg_pkey_stock_prices",
        "stg_ix_stock_prices_date",
    }
    assert len(STAGING_TO_CANONICAL) == len(INDEX_DDL) == 3


def test_stock_price_model_has_date_index():
    """market_sync 按日期过滤/聚合需要 (date) 索引。"""
    index_names = {ix.name for ix in StockPrice.__table__.indexes}
    assert "ix_market_stock_prices_date" in index_names


def test_uuid_mixin_no_longer_declares_id_index():
    """UUIDMixin 去掉 index=True 后，metadata 里不应再有任何 ix_*_id 冗余索引。"""
    from core.base import Base

    offenders = []
    for table in Base.metadata.sorted_tables:
        if "id" not in table.columns:
            continue
        if table.columns["id"].index is True:
            offenders.append(f"{table.schema}.{table.name}.id(index=True)")
        for ix in table.indexes:
            if ix.name and ix.name.endswith("_id") and list(ix.columns.keys()) == ["id"]:
                offenders.append(f"{table.schema}.{table.name}:{ix.name}")
    assert offenders == [], f"仍声明冗余 id 索引: {offenders}"
