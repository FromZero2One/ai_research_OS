"""Tests for core.market_sync — the daily full-market A-share snapshot job."""

from __future__ import annotations

import datetime as dt
import faulthandler
import types

import pytest
from sqlalchemy import select

import core.market_sync as ms
from core.market_sync import market_data_update
from market.models import StockPrice

# The snapshot fetch + index-date fetch hit Sina over HTTP — never in tests.
pytestmark = pytest.mark.asyncio


def _bar(ticker: str, date: dt.date, close: float = 10.0) -> dict:
    return {
        "ticker": ticker,
        "date": date,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": 1000,
        "adjusted_close": None,
    }


async def _seed(session, bars: list[dict]) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    stmt = pg_insert(StockPrice).values(bars)
    await session.execute(stmt)
    await session.commit()


async def _seed_stale_normal_bars(session) -> dt.date:
    """Seed a normal past bar for an A-share ticker; return that date."""
    d = dt.date(2026, 11, 27)
    await _seed(session, [_bar("600519", d)])
    return d


class _FakeResponse:
    def __init__(self, text: str):
        self.text = text

    def json(self):
        import json

        return json.loads(self.text)


class _FakeClient:
    """Stands in for httpx.AsyncClient inside market_data_update."""

    def __init__(self, index_text: str):
        self._index_text = index_text
        self.snapshot_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None):
        if "getHQNodeData" in url:
            self.snapshot_calls += 1
            page = (params or {}).get("page", 1)
            # page 1 carries one row; later pages are empty so the
            # pagination loop in _fetch_snapshot terminates.
            body = (
                '[{"code":"600519","open":10.0,"high":11.0,"low":9.5,"trade":10.8,"volume":1000}]'
                if page == 1
                else "[]"
            )
            return _FakeResponse(body)
        return _FakeResponse(self._index_text)


async def _run_update(monkeypatch, target_date: str, test_session) -> dict:
    import contextlib

    fake = _FakeClient(f"{'x' * 10} 2026-11-30 {'y' * 10}")
    # Patch the httpx name inside core.market_sync's namespace (not the
    # global httpx module) so no real HTTP can ever be attempted.
    monkeypatch.setattr(ms, "httpx", types.SimpleNamespace(AsyncClient=lambda **kwargs: fake))

    async def _fake_latest(client):
        return dt.date.fromisoformat(target_date)

    monkeypatch.setattr(ms, "_latest_trading_date", _fake_latest)

    # market_data_update opens its own sessions via managed_session(); bind
    # those to the test session (NullPool engine, test DB) instead of the
    # production factory, which deadlocks under pytest-asyncio's Proactor
    # loop on Windows.
    @contextlib.asynccontextmanager
    async def _test_managed_session():
        yield test_session
        await test_session.commit()

    monkeypatch.setattr(ms, "managed_session", _test_managed_session)

    faulthandler.dump_traceback_later(20, exit=True)
    try:
        result = await market_data_update()
    finally:
        faulthandler.cancel_dump_traceback_later()
    return result, fake


async def test_future_dirty_bar_on_non_a_share_does_not_skip(test_session, monkeypatch):
    """A non-A-share ticker (e.g. legacy US data) holding a future-dated bar
    must NOT make the job believe the market is already up to date."""
    await _seed_stale_normal_bars(test_session)
    # the poison: a future-dated bar on a non-A-share ticker
    await _seed(test_session, [_bar("TESTUS", dt.date(2099, 1, 1))])

    result, fake = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok", f"job skipped: {result}"
    assert fake.snapshot_calls >= 1


async def test_future_dirty_bar_on_an_a_share_does_not_skip(test_session, monkeypatch):
    """The real historical failure path: dirty future-dated bars ingested for
    an ordinary A-share ticker (e.g. 2099 rows from an external source) must
    not suppress the daily update for the rest of the market."""
    await _seed_stale_normal_bars(test_session)
    await _seed(test_session, [_bar("000001", dt.date(2099, 12, 31))])

    result, fake = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok", f"job skipped: {result}"
    assert fake.snapshot_calls >= 1


async def test_idempotent_same_day_rerun(test_session, monkeypatch):
    """Running the update twice for the same trading day writes no dupes and
    the second run reports up_to_date (no new bars)."""
    await _seed_stale_normal_bars(test_session)

    result1, _ = await _run_update(monkeypatch, "2026-11-30", test_session)
    assert result1["status"] == "ok"

    count = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.date == dt.date(2026, 11, 30))
            )
        )
        .scalars()
        .all()
    )
    assert len(count) >= 1
    first_run_rows = len(count)

    result2, _ = await _run_update(monkeypatch, "2026-11-30", test_session)
    assert result2["status"] == "up_to_date", f"second run re-wrote: {result2}"

    count2 = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.date == dt.date(2026, 11, 30))
            )
        )
        .scalars()
        .all()
    )
    assert len(count2) == first_run_rows
