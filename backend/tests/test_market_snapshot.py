"""market.stock_snapshot 本地快照表读写单测（DB）。"""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from market.models import StockSnapshot
from market.snapshot import (
    load_latest_snapshot,
    snapshot_rows_from_fetch,
    upsert_stock_snapshot,
)


@pytest.mark.fast
def test_snapshot_rows_from_fetch_maps_close_to_price():
    rows = snapshot_rows_from_fetch(
        [
            {
                "ticker": "600519",
                "name": "贵州茅台",
                "close": 1500.0,
                "turnover": 0.3,
                "market_cap": 1.88e12,
                "float_market_cap": 1.88e12,
                "_settlement": 1490.0,
            },
            {"ticker": "", "close": 1.0},
        ],
        dt.date(2026, 12, 16),
    )

    assert rows == [
        {
            "ticker": "600519",
            "trade_date": dt.date(2026, 12, 16),
            "name": "贵州茅台",
            "price": 1500.0,
            "turnover": 0.3,
            "market_cap": 1.88e12,
            "float_market_cap": 1.88e12,
        }
    ]


async def test_upsert_stock_snapshot_idempotent_and_overwrites_same_day(test_session):
    day = dt.date(2026, 12, 16)
    first = [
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
    ]
    assert await upsert_stock_snapshot(test_session, day, first) == 2
    await test_session.flush()

    updated = [
        {
            "ticker": "600519",
            "name": "贵州茅台",
            "price": 1510.0,
            "turnover": 0.4,
            "market_cap": 1.9e12,
            "float_market_cap": 1.9e12,
        }
    ]
    assert await upsert_stock_snapshot(test_session, day, updated) == 1
    await test_session.flush()

    rows = (
        (await test_session.execute(select(StockSnapshot).order_by(StockSnapshot.ticker)))
        .scalars()
        .all()
    )
    assert [r.ticker for r in rows] == ["300750", "600519"]
    moutai = next(r for r in rows if r.ticker == "600519")
    assert moutai.price == 1510.0
    assert moutai.turnover == 0.4
    assert moutai.source == "sina"
    assert moutai.fetched_at is not None


async def test_load_latest_snapshot_picks_max_date_and_sorts(test_session):
    await upsert_stock_snapshot(
        test_session,
        dt.date(2026, 12, 15),
        [{"ticker": "000001", "name": "平安银行", "price": 10.5}],
    )
    await upsert_stock_snapshot(
        test_session,
        dt.date(2026, 12, 16),
        [
            {"ticker": "600519", "name": "贵州茅台", "price": 1500.0},
            {"ticker": "300750", "name": "宁德时代", "price": 200.0},
        ],
    )
    await test_session.flush()

    latest = await load_latest_snapshot(test_session)

    assert latest is not None
    asof, rows = latest
    assert asof == dt.date(2026, 12, 16)
    assert [r["ticker"] for r in rows] == ["300750", "600519"]
    assert all(r["data_asof"] == "2026-12-16" for r in rows)


async def test_load_latest_snapshot_empty_table_returns_none(test_session):
    assert await load_latest_snapshot(test_session) is None
