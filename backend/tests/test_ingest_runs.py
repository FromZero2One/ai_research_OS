"""ingest_runs 审计写入 + 历史日线批级审计 DB 测试。"""

from __future__ import annotations

import datetime as dt
from contextlib import asynccontextmanager

from sqlalchemy import select

from market import ingest_log
from market import price_history as ph
from market.models import IngestRun


async def _all_runs(session) -> list[IngestRun]:
    return list((await session.execute(select(IngestRun).order_by(IngestRun.started_at))).scalars())


async def test_record_ingest_run_persists_all_fields(test_session):
    started = dt.datetime(2026, 12, 25, 10, 0, 0, tzinfo=dt.UTC)
    finished = dt.datetime(2026, 12, 25, 10, 0, 5, tzinfo=dt.UTC)

    await ingest_log.record_ingest_run(
        source="eastmoney",
        dataset="yjbb",
        trade_date=dt.date(2026, 9, 30),
        started_at=started,
        finished_at=finished,
        status="ok",
        row_count=3,
        content_hash="a" * 64,
        file_path="data/raw/eastmoney/yjbb/2026-09-30/20261225T100000Z.json.gz",
        error_message=None,
    )

    runs = await _all_runs(test_session)
    assert len(runs) == 1
    run = runs[0]
    assert run.source == "eastmoney"
    assert run.dataset == "yjbb"
    assert run.trade_date == dt.date(2026, 9, 30)
    assert run.started_at == started
    assert run.finished_at == finished
    assert run.status == "ok"
    assert run.row_count == 3
    assert run.content_hash == "a" * 64
    assert run.file_path.endswith(".json.gz")
    assert run.error_message is None


async def test_record_ingest_run_truncates_error_message(test_session):
    await ingest_log.record_ingest_run(
        source="sina",
        dataset="market_snapshot",
        trade_date=dt.date(2026, 12, 25),
        started_at=dt.datetime.now(dt.UTC),
        status="rejected",
        error_message="x" * 500,
    )

    runs = await _all_runs(test_session)
    assert len(runs) == 1
    assert len(runs[0].error_message or "") == 300


async def test_record_ingest_run_never_raises_when_db_unavailable(monkeypatch):
    @asynccontextmanager
    async def _boom():
        raise RuntimeError("db down")
        yield  # pragma: no cover

    monkeypatch.setattr(ingest_log, "managed_session", _boom)

    await ingest_log.record_ingest_run(
        source="sina",
        dataset="price_history",
        trade_date=dt.date(2026, 12, 25),
        started_at=dt.datetime.now(dt.UTC),
        status="failed",
        error_message="db down",
    )  # 不抛异常即通过


async def test_fetch_daily_from_sina_records_batch_ingest_run(test_session, monkeypatch):
    payload = {
        "sh601288": {
            "bars": [{"date": "2024-06-07", "close": 4.26, "volume": 100.0}],
            "factors": [],
        }
    }
    monkeypatch.setattr(
        ph, "_fetch_sina_batch_sync", lambda symbols, start, end, timeout=1800: payload
    )

    await ph.fetch_daily_from_sina(
        test_session,
        ["601288"],
        dt.date(2010, 1, 1),
        dt.date(2026, 12, 14),
    )

    runs = await _all_runs(test_session)
    history_runs = [r for r in runs if r.dataset == "price_history"]
    assert len(history_runs) == 1
    run = history_runs[0]
    assert run.source == "sina"
    assert run.status == "ok"
    assert run.row_count == 1
    assert run.trade_date == dt.date(2026, 12, 14)
    assert run.file_path is None  # 历史日线不落原始文件


async def test_fetch_daily_from_sina_records_failed_batch(test_session, monkeypatch):
    def _boom(symbols, start, end, timeout=1800):
        raise RuntimeError("sina down")

    async def _no_sleep(_):
        return None

    monkeypatch.setattr(ph, "_fetch_sina_batch_sync", _boom)
    monkeypatch.setattr("asyncio.sleep", _no_sleep)

    out = await ph.fetch_daily_from_sina(
        test_session,
        ["601288"],
        dt.date(2010, 1, 1),
        dt.date(2026, 12, 14),
    )

    assert out == {}
    runs = await _all_runs(test_session)
    history_runs = [r for r in runs if r.dataset == "price_history"]
    assert len(history_runs) == 1
    run = history_runs[0]
    assert run.status == "failed"
    assert "sina down" in (run.error_message or "")
    assert run.file_path is None
