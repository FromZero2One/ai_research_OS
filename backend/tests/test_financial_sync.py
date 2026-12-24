"""财务数据定时更新任务单测 — 三类数据源调用与失败隔离。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline import financial_sync


@pytest.fixture
def sync_env(monkeypatch):
    calls: list[tuple[str, str]] = []

    async def _ok(db, date):
        calls.append(("ok", date))
        return 10

    monkeypatch.setattr("screener.ingest._latest_report_date", lambda: "20260630")
    monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", _ok)
    monkeypatch.setattr("screener.ingest.ingest_marketwide_main_finance", _ok)
    monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", _ok)
    return calls


async def test_runs_all_families(test_session: AsyncSession, sync_env):
    result = await financial_sync.financial_data_update(db=test_session)

    assert result["report_date"] == "20260630"
    assert set(result["families"]) == {"yjbb", "main_finance", "bs_cf"}
    assert all(v == {"status": "ok", "count": 10} for v in result["families"].values())
    assert len(sync_env) == 3


async def test_failure_is_isolated(test_session: AsyncSession, monkeypatch):
    async def _fail(db, date):
        raise RuntimeError("eastmoney blocked")

    async def _ok(db, date):
        return 5

    monkeypatch.setattr("screener.ingest._latest_report_date", lambda: "20260630")
    monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", _fail)
    monkeypatch.setattr("screener.ingest.ingest_marketwide_main_finance", _ok)
    monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", _ok)

    result = await financial_sync.financial_data_update(db=test_session)

    assert result["families"]["yjbb"]["status"] == "failed"
    assert "eastmoney blocked" in result["families"]["yjbb"]["error"]
    assert result["families"]["main_finance"] == {"status": "ok", "count": 5}
    assert result["families"]["bs_cf"] == {"status": "ok", "count": 5}


async def _financial_freshness(session):
    from sqlalchemy import select

    from market.models import DataFreshness

    return (
        await session.execute(
            select(DataFreshness).where(
                DataFreshness.ticker == "__MARKET__",
                DataFreshness.data_type == "financials",
            )
        )
    ).scalar_one_or_none()


async def test_ok_writes_market_freshness(test_session: AsyncSession, sync_env):
    await financial_sync.financial_data_update(db=test_session)

    row = await _financial_freshness(test_session)
    assert row is not None
    assert row.status == "ok"
    assert row.record_count == 30
    assert row.error_message is None


async def test_partial_failure_writes_freshness_error(test_session: AsyncSession, monkeypatch):
    async def _fail(db, date):
        raise RuntimeError("eastmoney blocked")

    async def _ok(db, date):
        return 5

    monkeypatch.setattr("screener.ingest._latest_report_date", lambda: "20260630")
    monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", _fail)
    monkeypatch.setattr("screener.ingest.ingest_marketwide_main_finance", _ok)
    monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", _ok)

    result = await financial_sync.financial_data_update(db=test_session)

    assert result["families"]["yjbb"]["status"] == "failed"
    row = await _financial_freshness(test_session)
    assert row is not None
    assert row.status == "error"
    assert row.record_count == 10
    assert "yjbb" in (row.error_message or "")
    assert "eastmoney blocked" in (row.error_message or "")


async def test_report_date_failure_writes_freshness_error(test_session: AsyncSession, monkeypatch):
    def _boom():
        raise RuntimeError("calendar broken")

    monkeypatch.setattr("screener.ingest._latest_report_date", _boom)

    result = await financial_sync.financial_data_update(db=test_session)

    assert "error" in result
    row = await _financial_freshness(test_session)
    assert row is not None
    assert row.status == "error"
    assert "calendar broken" in (row.error_message or "")
