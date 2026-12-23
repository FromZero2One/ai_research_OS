"""回测 Point-in-Time — 公告日晚于调仓日的财务数据不得进入该期。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy.ext.asyncio import AsyncSession

from market.models import FinancialMetric
from screener.backtest_data import _load_financials_by_period


async def test_announcement_date_filters_future_data(test_session: AsyncSession):
    rows = [
        # AAA：调仓日前已公告（报告期截止日 08-31 之前 → 不被钳制）
        ("AAA", "net_income", 5e8, dt.date(2026, 7, 20)),
        ("AAA", "total_assets", 8e9, None),  # 无公告日 → 借用同票该期公告日
        # BBB：调仓日后才公告 → 不应进入 2026-08-15 调仓
        # （公告日须在披露截止日 08-31 前，否则会被钳制到截止日而变为可见）
        ("BBB", "net_income", 6e8, dt.date(2026, 8, 20)),
        ("BBB", "total_assets", 9e9, None),
    ]
    for ticker, metric, value, announced in rows:
        test_session.add(
            FinancialMetric(
                ticker=ticker,
                fiscal_year=2026,
                fiscal_period="Q2",
                metric_name=metric,
                metric_value=value,
                announcement_date=announced,
            )
        )
    await test_session.flush()

    loaded = await _load_financials_by_period(
        test_session,
        [(2026, "Q2")],
        {(2026, "Q2"): dt.date(2026, 8, 15)},
    )
    by_ticker = loaded[(2026, "Q2")]
    assert "AAA" in by_ticker
    assert "BBB" not in by_ticker
    assert {e.metric_name for e in by_ticker["AAA"]} == {"net_income", "total_assets"}


async def test_legacy_rows_without_announcement_date_are_kept(test_session: AsyncSession):
    test_session.add(
        FinancialMetric(
            ticker="CCC",
            fiscal_year=2026,
            fiscal_period="Q2",
            metric_name="net_income",
            metric_value=3e8,
        )
    )
    await test_session.flush()
    loaded = await _load_financials_by_period(
        test_session, [(2026, "Q2")], {(2026, "Q2"): dt.date(2026, 1, 1)}
    )
    assert "CCC" in loaded[(2026, "Q2")]


async def test_load_financials_by_period_batches_into_single_query(test_session, monkeypatch):
    """多报告期一次查询加载，PIT 钳制 / asof 过滤 / 缺期空字典语义不变。"""
    from screener.backtest_data import _load_financials_by_period

    rows = [
        # 2025 Q4 AAA：同票同期多指标（公告日均在截止日 2026-04-30 前）
        ("AAA", 2025, "Q4", "net_income", 1.0, dt.date(2026, 4, 1)),
        ("AAA", 2025, "Q4", "total_assets", 2.0, dt.date(2026, 4, 20)),
        # 2026 Q1 BBB：公告日晚于 asof（04-10）→ 过滤
        ("BBB", 2026, "Q1", "net_income", 3.0, dt.date(2026, 4, 25)),
        # 2025 Q2 CCC：滚动公告日（10-30）钳制到披露截止日 08-31 后可见
        ("CCC", 2025, "Q2", "net_income", 4.0, dt.date(2025, 10, 30)),
    ]
    for ticker, year, period, metric, value, announced in rows:
        test_session.add(
            FinancialMetric(
                ticker=ticker,
                fiscal_year=year,
                fiscal_period=period,
                metric_name=metric,
                metric_value=value,
                announcement_date=announced,
            )
        )
    await test_session.flush()

    calls: list[str] = []
    orig_execute = test_session.execute

    async def counting_execute(stmt, *args, **kwargs):
        calls.append(str(stmt))
        return await orig_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(test_session, "execute", counting_execute)
    loaded = await _load_financials_by_period(
        test_session,
        [(2025, "Q2"), (2025, "Q4"), (2026, "Q1"), (2026, "Q2")],
        {
            (2025, "Q2"): dt.date(2025, 8, 31),
            (2026, "Q1"): dt.date(2026, 4, 10),
        },
    )

    assert len(calls) == 1
    assert set(loaded) == {(2025, "Q2"), (2025, "Q4"), (2026, "Q1"), (2026, "Q2")}
    assert loaded[(2026, "Q2")] == {}
    assert {e.metric_name for e in loaded[(2025, "Q4")]["AAA"]} == {"net_income", "total_assets"}
    assert "BBB" not in loaded[(2026, "Q1")]
    assert "CCC" in loaded[(2025, "Q2")]
