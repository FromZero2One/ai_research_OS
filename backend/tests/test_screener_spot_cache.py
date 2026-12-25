"""选股读取本地快照（market.stock_snapshot）单测 — 不再实时抓外网/Redis 缓存。"""

from __future__ import annotations

import datetime as dt

import pytest

from core.exceptions import DataSourceError
from market.snapshot import upsert_stock_snapshot
from screener.screening import fetch_market_spot


async def test_empty_snapshot_raises_with_daily_update_guidance(test_session):
    with pytest.raises(DataSourceError) as exc:
        await fetch_market_spot(test_session)

    msg = str(exc.value)
    assert "market.stock_snapshot" in msg
    assert "行情日更" in msg
    assert "/api/v1/scheduler/run/market_data_update" in msg


async def test_returns_latest_trade_date_rows_sorted_with_fields(test_session):
    await upsert_stock_snapshot(
        test_session,
        dt.date(2026, 12, 15),
        [
            {
                "ticker": "000001",
                "name": "平安银行",
                "price": 10.5,
                "turnover": 1.2,
                "market_cap": 2e11,
                "float_market_cap": 1.8e11,
            }
        ],
    )
    await upsert_stock_snapshot(
        test_session,
        dt.date(2026, 12, 16),
        [
            {
                "ticker": "600519",
                "name": "贵州茅台",
                "price": 1500.0,
                "turnover": 0.3,
                "market_cap": 1.88e12,
                "float_market_cap": 1.88e12,
            },
            {
                "ticker": "300750",
                "name": "宁德时代",
                "price": 200.0,
                "turnover": 1.0,
                "market_cap": 8.8e11,
                "float_market_cap": 7.5e11,
            },
        ],
    )
    await test_session.flush()

    rows, asof = await fetch_market_spot(test_session)

    assert asof == dt.date(2026, 12, 16)
    assert [r["ticker"] for r in rows] == ["300750", "600519"]
    by_ticker = {r["ticker"]: r for r in rows}
    assert by_ticker["600519"] == {
        "ticker": "600519",
        "name": "贵州茅台",
        "price": 1500.0,
        "turnover": 0.3,
        "market_cap": 1.88e12,
        "float_market_cap": 1.88e12,
        "data_asof": "2026-12-16",
    }
    assert by_ticker["300750"]["float_market_cap"] == 7.5e11
