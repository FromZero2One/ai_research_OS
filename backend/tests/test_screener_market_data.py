"""_ensure_market_data 补采决策单测（采集函数全部 mock，不触网）。"""

from __future__ import annotations

from unittest.mock import AsyncMock

from sqlalchemy.ext.asyncio import AsyncSession

import screener.service as svc
from market.models import FinancialMetric


async def _seed(db: AsyncSession, metric: str, value: float = 1.0) -> None:
    # 报告期从 _latest_fiscal 动态取：硬编码年份/季度会随季度滚动腐烂
    from screener.service import _latest_fiscal

    _, year, period = _latest_fiscal()
    db.add(
        FinancialMetric(
            ticker="600519",
            metric_name=metric,
            metric_value=value,
            fiscal_year=year,
            fiscal_period=period,
        )
    )
    await db.flush()


class TestEnsureMarketData:
    async def test_latest_period_skips_when_metric_present(
        self, test_session: AsyncSession, monkeypatch
    ):
        """最新期已有指标 → 不触发最新期补采；历史期 TTM 补拉不受影响。"""
        await _seed(test_session, "current_ratio", 5.59)
        main = AsyncMock(return_value=0)
        yjbb = AsyncMock(return_value=0)
        bs_cf = AsyncMock(return_value=0)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_main_finance", main)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", yjbb)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", bs_cf)

        await svc._ensure_market_data(test_session, {"current_ratio"})

        main.assert_not_awaited()

    async def test_triggers_main_finance_when_missing(
        self, test_session: AsyncSession, monkeypatch
    ):
        main = AsyncMock(return_value=0)
        yjbb = AsyncMock(return_value=0)
        bs_cf = AsyncMock(return_value=0)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_main_finance", main)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", yjbb)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", bs_cf)

        changed = await svc._ensure_market_data(test_session, {"current_ratio"})

        assert changed is True
        main.assert_awaited_once()

    async def test_history_backfill_for_ttm(self, test_session: AsyncSession, monkeypatch):
        """TTM 地基：历史期缺数据时按期触发 yjbb + bs/cf 补拉。"""
        from screener.service import _latest_fiscal

        _, year, period = _latest_fiscal()
        yjbb = AsyncMock(return_value=0)
        bs_cf = AsyncMock(return_value=0)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", yjbb)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", bs_cf)

        changed = await svc._ensure_history_data(test_session, year - 1, period)

        assert changed is True
        yjbb.assert_awaited_once()
        bs_cf.assert_awaited_once()

    async def test_triggers_yjbb_and_bs_cf(self, test_session: AsyncSession, monkeypatch):
        yjbb = AsyncMock(return_value=0)
        bs_cf = AsyncMock(return_value=0)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", yjbb)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", bs_cf)

        changed = await svc._ensure_market_data(test_session, {"roe", "debt_to_equity"})

        assert changed is True
        # 最新期 1 次 + 历史期 TTM 补拉（次数随报告期滚动，≥1 即可）
        assert yjbb.await_count >= 1
        assert bs_cf.await_count >= 1

    async def test_source_failure_isolated(self, test_session: AsyncSession, monkeypatch):
        yjbb = AsyncMock(side_effect=RuntimeError("yjbb down"))
        main = AsyncMock(return_value=0)
        bs_cf = AsyncMock(return_value=0)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", yjbb)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_main_finance", main)
        monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", bs_cf)

        changed = await svc._ensure_market_data(test_session, {"roe", "current_ratio"})

        assert changed is True  # yjbb 失败，但 F10 仍补采成功
        assert yjbb.await_count >= 1
        main.assert_awaited_once()
