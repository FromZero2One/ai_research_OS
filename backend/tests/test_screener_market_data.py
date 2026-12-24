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
    @staticmethod
    def _patch_all(monkeypatch) -> dict[str, AsyncMock]:
        mocks = {
            "yjbb": AsyncMock(return_value=0),
            "main": AsyncMock(return_value=0),
            "bs_cf": AsyncMock(return_value=0),
            "bvps": AsyncMock(return_value=0),
        }
        monkeypatch.setattr("screener.ingest.ingest_marketwide_yjbb", mocks["yjbb"])
        monkeypatch.setattr("screener.ingest.ingest_marketwide_main_finance", mocks["main"])
        monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", mocks["bs_cf"])
        monkeypatch.setattr("screener.ingest.ingest_marketwide_bvps", mocks["bvps"])
        return mocks

    async def test_latest_period_skips_when_metric_present(
        self, test_session: AsyncSession, monkeypatch
    ):
        """最新期已有指标 → 不触发最新期补采（历史期 TTM 补拉单测见下）。"""
        await _seed(test_session, "current_ratio", 5.59)
        mocks = self._patch_all(monkeypatch)
        history = AsyncMock(return_value=False)
        monkeypatch.setattr(svc, "_ensure_history_data", history)

        await svc._ensure_market_data(test_session, {"current_ratio"})

        mocks["main"].assert_not_awaited()
        history.assert_awaited()

    async def test_triggers_main_finance_when_missing(
        self, test_session: AsyncSession, monkeypatch
    ):
        mocks = self._patch_all(monkeypatch)
        monkeypatch.setattr(svc, "_ensure_history_data", AsyncMock(return_value=False))

        changed = await svc._ensure_market_data(test_session, {"current_ratio"})

        assert changed is True
        mocks["main"].assert_awaited_once()

    async def test_history_backfill_for_ttm(self, test_session: AsyncSession, monkeypatch):
        """TTM 地基：历史期缺数据时按期触发 yjbb + F10 + bs/cf 补拉。"""
        from screener.service import _latest_fiscal

        _, year, period = _latest_fiscal()
        mocks = self._patch_all(monkeypatch)

        changed = await svc._ensure_history_data(test_session, year - 1, period)

        assert changed is True
        mocks["yjbb"].assert_awaited_once()
        mocks["main"].assert_awaited_once()
        mocks["bs_cf"].assert_awaited_once()
        mocks["bvps"].assert_not_awaited()  # 缺非 bvps 的 yjbb 指标 → 整组重灌

    async def test_history_backfills_only_bvps_when_other_yjbb_present(
        self, test_session: AsyncSession, monkeypatch
    ):
        """历史期其他 yjbb 指标已在、仅缺 bvps → 走 bvps 单列补拉，不重灌 yjbb。"""
        from market.models import FinancialMetric
        from screener.service import _latest_fiscal

        _, year, period = _latest_fiscal()
        hy = year - 1
        for metric in ("roe", "revenue", "net_income", "eps", "gross_margin"):
            test_session.add(
                FinancialMetric(
                    ticker="600519",
                    metric_name=metric,
                    metric_value=1.0,
                    fiscal_year=hy,
                    fiscal_period=period,
                )
            )
        for metric in (
            "roic",
            "fcff",
            "operating_cash_flow",
            "total_assets",
            "accounts_receivable",
            "inventory",
        ):
            test_session.add(
                FinancialMetric(
                    ticker="600519",
                    metric_name=metric,
                    metric_value=1.0,
                    fiscal_year=hy,
                    fiscal_period=period,
                )
            )
        await test_session.flush()
        mocks = self._patch_all(monkeypatch)

        changed = await svc._ensure_history_data(test_session, hy, period)

        assert changed is True
        mocks["bvps"].assert_awaited_once()
        mocks["yjbb"].assert_not_awaited()
        mocks["main"].assert_not_awaited()

    async def test_triggers_yjbb_and_bs_cf(self, test_session: AsyncSession, monkeypatch):
        mocks = self._patch_all(monkeypatch)

        changed = await svc._ensure_market_data(test_session, {"roe", "debt_to_equity"})

        assert changed is True
        # 最新期 1 次 + 历史期 TTM 补拉（次数随报告期滚动，≥1 即可）
        assert mocks["yjbb"].await_count >= 1
        assert mocks["bs_cf"].await_count >= 1

    async def test_source_failure_isolated(self, test_session: AsyncSession, monkeypatch):
        mocks = self._patch_all(monkeypatch)
        mocks["yjbb"].side_effect = RuntimeError("yjbb down")
        monkeypatch.setattr(svc, "_ensure_history_data", AsyncMock(return_value=False))

        changed = await svc._ensure_market_data(test_session, {"roe", "current_ratio"})

        assert changed is True  # yjbb 失败，但 F10 仍补采成功
        assert mocks["yjbb"].await_count >= 1
        mocks["main"].assert_awaited_once()
