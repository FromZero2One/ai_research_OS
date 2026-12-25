"""财务采集契约接线 DB 测试：拒绝不发布、合法发布并写审计与原始文件。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from market import contracts
from market.models import FinancialMetric, IngestRun
from screener.ingest import ingest_marketwide_yjbb


async def _runs(session) -> list[IngestRun]:
    return list(
        (
            await session.execute(
                select(IngestRun).where(IngestRun.dataset == "yjbb").order_by(IngestRun.started_at)
            )
        ).scalars()
    )


async def _metrics(session) -> list[FinancialMetric]:
    return list((await session.execute(select(FinancialMetric))).scalars())


@pytest.fixture
def small_sample(monkeypatch):
    """单测只 mock 1–3 行小样本：仅放开 yjbb 最小行数阈值（生产阈值不降）。"""
    monkeypatch.setitem(contracts.DATASET_MIN_ROWS, "yjbb", 1)


async def test_empty_raw_rejected_not_published(test_session, monkeypatch):
    monkeypatch.setattr("screener.ingest.fetch_yjbb_raw", AsyncMock(return_value=[]))

    with pytest.raises(ValueError, match="数据契约校验失败"):
        await ingest_marketwide_yjbb(test_session, date="20240930")

    assert await _metrics(test_session) == []
    runs = await _runs(test_session)
    assert len(runs) == 1
    run = runs[0]
    assert run.status == "rejected"
    assert run.row_count == 0
    assert "空响应" in (run.error_message or "")
    assert run.file_path is not None
    assert Path(run.file_path).is_file()
    assert run.content_hash is not None


async def test_invalid_ticker_rejected_with_raw_written(test_session, monkeypatch, small_sample):
    raw = [{"股票代码": "bad", "净资产收益率": 26.0}]
    monkeypatch.setattr("screener.ingest.fetch_yjbb_raw", AsyncMock(return_value=raw))

    with pytest.raises(ValueError, match="ticker 合法比例过低"):
        await ingest_marketwide_yjbb(test_session, date="20240930")

    assert await _metrics(test_session) == []
    runs = await _runs(test_session)
    assert len(runs) == 1
    assert runs[0].status == "rejected"
    assert runs[0].row_count == 1
    assert runs[0].file_path is not None
    assert Path(runs[0].file_path).is_file()


async def test_small_sample_below_production_threshold_rejected(test_session, monkeypatch):
    raw = [{"股票代码": "600519", "净资产收益率": 26.0}]
    monkeypatch.setattr("screener.ingest.fetch_yjbb_raw", AsyncMock(return_value=raw))

    with pytest.raises(ValueError, match="行数不足"):
        await ingest_marketwide_yjbb(test_session, date="20240930")

    assert await _metrics(test_session) == []
    runs = await _runs(test_session)
    assert len(runs) == 1
    assert runs[0].status == "rejected"
    assert "行数不足" in (runs[0].error_message or "")


async def test_valid_small_sample_publishes_and_records_ok(test_session, monkeypatch, small_sample):
    raw = [
        {
            "股票代码": "600519",
            "净资产收益率": 26.0,
            "销售毛利率": 91.5,
            "营业总收入-营业总收入": 1.2e11,
            "净利润-净利润": 6.0e10,
        }
    ]
    monkeypatch.setattr("screener.ingest.fetch_yjbb_raw", AsyncMock(return_value=raw))

    n = await ingest_marketwide_yjbb(test_session, date="20240930")
    await test_session.flush()

    assert n == 1
    metrics = await _metrics(test_session)
    assert {m.ticker for m in metrics} == {"600519"}
    runs = await _runs(test_session)
    assert len(runs) == 1
    run = runs[0]
    assert run.status == "ok"
    assert run.row_count == 1
    assert run.content_hash is not None
    assert run.file_path is not None
    assert Path(run.file_path).is_file()
    assert run.trade_date is not None
    assert run.trade_date.isoformat() == "2024-09-30"


async def test_fetch_exception_records_failed_and_reraises(test_session, monkeypatch):
    monkeypatch.setattr(
        "screener.ingest.fetch_yjbb_raw", AsyncMock(side_effect=RuntimeError("eastmoney down"))
    )

    with pytest.raises(RuntimeError, match="eastmoney down"):
        await ingest_marketwide_yjbb(test_session, date="20240930")

    assert await _metrics(test_session) == []
    runs = await _runs(test_session)
    assert len(runs) == 1
    assert runs[0].status == "failed"
    assert "eastmoney down" in (runs[0].error_message or "")
    assert runs[0].file_path is None
