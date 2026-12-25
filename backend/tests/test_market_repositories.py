"""Market 仓库层与数据库约束回归 — 唯一约束、索引与幂等 upsert。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import UniqueConstraint, select
from sqlalchemy.ext.asyncio import AsyncSession

from market.domain import FinancialMetricEntry, PriceEntry
from market.models import DataFreshness, FinancialMetric, StockPrice
from market.repositories import FinancialRepository, FreshnessRepository, PriceRepository


def test_financial_metric_unique_constraint_and_period_index():
    table = FinancialMetric.__table__
    uqs = {c.name for c in table.constraints if isinstance(c, UniqueConstraint)}
    assert "uq_financial_metrics_ticker_year_period_metric" in uqs
    assert "ix_market_financial_metrics_year_period" in {ix.name for ix in table.indexes}


def test_data_freshness_unique_constraint():
    table = DataFreshness.__table__
    uqs = {c.name for c in table.constraints if isinstance(c, UniqueConstraint)}
    assert "uq_data_freshness_ticker_data_type" in uqs


def test_stock_prices_date_index_declared():
    table = StockPrice.__table__
    assert "ix_market_stock_prices_date" in {ix.name for ix in table.indexes}


async def test_freshness_upsert_is_idempotent(test_session: AsyncSession):
    repo = FreshnessRepository(test_session)
    first = await repo.upsert("600519", "prices", record_count=10, status="ok")
    second = await repo.upsert(
        "600519", "prices", record_count=12, status="error", error_message="boom"
    )
    assert first.ticker == "600519"
    assert second.ticker == "600519"

    rows = (
        (
            await test_session.execute(
                select(DataFreshness).where(
                    DataFreshness.ticker == "600519",
                    DataFreshness.data_type == "prices",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].status == "error"
    assert rows[0].record_count == 12
    assert rows[0].error_message == "boom"


async def test_financial_repo_upsert_skips_existing(test_session: AsyncSession):
    repo = FinancialRepository(test_session)
    entries = [
        FinancialMetricEntry(
            fiscal_year=2024,
            fiscal_period="Q4",
            metric_name="roe",
            metric_value=20.0,
            announcement_date=dt.date(2025, 4, 1),
            metric_unit="%",
        )
    ]
    inserted = await repo.upsert("600519", entries)
    skipped = await repo.upsert(
        "600519",
        [
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q4", metric_name="roe", metric_value=99.0
            )
        ],
    )
    assert inserted == 1
    assert skipped == 0

    row = (
        await test_session.execute(
            select(FinancialMetric).where(FinancialMetric.ticker == "600519")
        )
    ).scalar_one()
    assert row.metric_value == 20.0
    assert row.announcement_date == dt.date(2025, 4, 1)
    assert row.metric_unit == "%"


async def test_price_repo_upsert_skips_existing(test_session: AsyncSession):
    repo = PriceRepository(test_session)
    day = dt.date(2026, 1, 5)
    inserted = await repo.upsert("600519", [PriceEntry(date=day, close=10.0)])
    skipped = await repo.upsert("600519", [PriceEntry(date=day, close=11.0)])
    assert inserted == 1
    assert skipped == 0

    row = (
        await test_session.execute(
            select(StockPrice).where(StockPrice.ticker == "600519", StockPrice.date == day)
        )
    ).scalar_one()
    assert row.close == 10.0
    assert row.source == "sina"
    assert row.adj_type == "raw+hfq"


async def test_price_repo_upsert_persists_custom_provenance(test_session: AsyncSession):
    repo = PriceRepository(test_session)
    day = dt.date(2026, 1, 6)
    inserted = await repo.upsert(
        "000001",
        [PriceEntry(date=day, close=9.5, source="eastmoney", adj_type="raw")],
    )
    assert inserted == 1
    row = (
        await test_session.execute(
            select(StockPrice).where(StockPrice.ticker == "000001", StockPrice.date == day)
        )
    ).scalar_one()
    assert row.source == "eastmoney"
    assert row.adj_type == "raw"


def test_dtos_preserve_all_model_fields():
    """DTO 往返不丢字段：PriceEntry.outstanding_share、FinancialMetricEntry 公告日/单位。"""
    from types import SimpleNamespace

    from market.domain import FreshnessEntry

    price = PriceEntry(
        date=dt.date(2026, 1, 5),
        close=10.0,
        adjusted_close=20.0,
        outstanding_share=1.25e9,
    )
    model_ns = SimpleNamespace(
        date=dt.date(2026, 1, 5),
        open=None,
        high=None,
        low=None,
        close=10.0,
        volume=None,
        adjusted_close=20.0,
        outstanding_share=1.25e9,
    )
    assert PriceEntry.from_model(model_ns).outstanding_share == 1.25e9
    assert PriceEntry.from_row(price.as_dict()).outstanding_share == 1.25e9
    assert price.as_dict()["outstanding_share"] == 1.25e9
    built = price.to_model(lambda **kw: SimpleNamespace(**kw), "600519")
    assert built.outstanding_share == 1.25e9

    fin = FinancialMetricEntry(
        fiscal_year=2025,
        fiscal_period="Q4",
        metric_name="roe",
        metric_value=12.0,
        announcement_date=dt.date(2026, 4, 1),
        metric_unit="%",
    )
    fin_ns = SimpleNamespace(
        fiscal_year=2025,
        fiscal_period="Q4",
        metric_name="roe",
        metric_value=12.0,
        reported_at=None,
        announcement_date=dt.date(2026, 4, 1),
        metric_unit="%",
    )
    from_model = FinancialMetricEntry.from_model(fin_ns)
    assert from_model.announcement_date == dt.date(2026, 4, 1)
    assert from_model.metric_unit == "%"
    from_row = FinancialMetricEntry.from_row(fin.as_dict())
    assert from_row.announcement_date == dt.date(2026, 4, 1)
    assert from_row.metric_unit == "%"
    assert fin.as_dict()["metric_unit"] == "%"
    assert fin.as_dict()["announcement_date"] == "2026-04-01"
    fin_built = fin.to_model(lambda **kw: SimpleNamespace(**kw), "600519")
    assert fin_built.announcement_date == dt.date(2026, 4, 1)
    assert fin_built.metric_unit == "%"

    fresh_ns = SimpleNamespace(
        ticker="600519",
        data_type="prices",
        checked_at=dt.datetime(2026, 1, 5, tzinfo=dt.UTC),
        record_count=3,
        status="ok",
        error_message=None,
    )
    fresh = FreshnessEntry.from_model(fresh_ns)
    assert fresh.last_fetched_at == fresh_ns.checked_at
    assert fresh.as_dict()["last_fetched_at"] == "2026-01-05T00:00:00+00:00"


async def test_financial_repo_get_for_ticker_logical_period_order(test_session: AsyncSession):
    """同一年度按 Q1→Q2→Q3→Q4→Annual 逻辑顺序，而不是字符串序（Annual < Q1）。"""
    repo = FinancialRepository(test_session)
    for year, period in (
        (2025, "Q4"),
        (2025, "Annual"),
        (2025, "Q2"),
        (2024, "Q4"),
        (2025, "Q1"),
        (2025, "Q3"),
    ):
        test_session.add(
            FinancialMetric(
                ticker="600519",
                fiscal_year=year,
                fiscal_period=period,
                metric_name="roe",
                metric_value=10.0,
            )
        )
    await test_session.flush()

    rows = await repo.get_for_ticker("600519")
    assert [(r.fiscal_year, r.fiscal_period) for r in rows] == [
        (2025, "Q1"),
        (2025, "Q2"),
        (2025, "Q3"),
        (2025, "Q4"),
        (2025, "Annual"),
        (2024, "Q4"),
    ]
