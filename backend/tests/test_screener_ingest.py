"""ingest 服务层单测（mock 子进程 + 内存库）。"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from market.models import FinancialMetric
from screener.ingest import fetch_main_finance_raw, fetch_yjbb_raw, upsert_metrics


@pytest.fixture(autouse=True)
def _small_sample_contract(monkeypatch):
    """单测 mock 小样本（1–3 行）：仅在此放开最小行数阈值，生产阈值不降。"""
    from market import contracts

    monkeypatch.setattr(contracts, "DATASET_MIN_ROWS", {k: 1 for k in contracts.DATASET_MIN_ROWS})


class TestFetchYjbbRaw:
    async def test_parses_child_output(self, monkeypatch):
        sample = [{"股票代码": "600519", "净资产收益率": 26.09}]
        monkeypatch.setattr(
            "market.akshare_executor.run_akshare_payload",
            lambda code, timeout=180: sample,
        )
        rows = await fetch_yjbb_raw("20240930")
        assert rows == sample

    async def test_child_failure_raises(self, monkeypatch):
        def _boom(code, timeout=180):
            raise RuntimeError("子进程失败")

        monkeypatch.setattr("market.akshare_executor.run_akshare_payload", _boom)
        with pytest.raises(RuntimeError):
            await fetch_yjbb_raw("20240930")


class TestFetchMainFinanceRaw:
    async def test_passes_report_date_filter(self, monkeypatch):
        captured: dict[str, str] = {}

        def fake_child(code, timeout=180):
            captured["code"] = code
            return [{"SECURITY_CODE": "600519"}]

        monkeypatch.setattr("market.akshare_executor.run_akshare_payload", fake_child)
        rows = await fetch_main_finance_raw("20260630")
        assert rows == [{"SECURITY_CODE": "600519"}]
        assert "2026-06-30" in captured["code"]


class TestParseMainFinanceRow:
    def test_maps_all_missing_metrics(self):
        from screener.ingest import parse_main_finance_row

        row = {
            "EPSJB": 35.57,
            "LD": 5.59,
            "SD": 4.27,
            "TOAZZL": 0.30,
            "CHZZL": 0.15,
            "YSZKZZL": 100.0,
            "TOTALOPERATEREVETZ": 1.30,
            "PARENTNETPROFITTZ": -1.95,
        }
        entries = {e.metric_name: e.metric_value for e in parse_main_finance_row(row, 2026, "Q2")}
        assert entries == {
            "eps": 35.57,
            "current_ratio": 5.59,
            "quick_ratio": 4.27,
            "asset_turnover": 0.30,
            "inventory_turnover": 0.15,
            "receivables_turnover": 100.0,
            "revenue_growth": 1.30,
            "net_income_growth": -1.95,
        }

    def test_missing_values_skipped(self):
        from screener.ingest import parse_main_finance_row

        assert parse_main_finance_row({"LD": None, "SECURITY_CODE": "600519"}, 2026, "Q2") == []


class TestUnitMap:
    def test_unit_map_covers_all_registered_metrics(self):
        """所有已注册指标都必须有标准单位（ingest._UNIT_MAP 由 registry 派生）。"""
        from screener.ingest import _UNIT_MAP
        from screener.registry import METRICS

        assert set(_UNIT_MAP) == set(METRICS)
        assert all(_UNIT_MAP[key] for key in METRICS)
        assert _UNIT_MAP["pe"] == "倍"
        assert _UNIT_MAP["market_cap"] == "元"
        assert _UNIT_MAP["turnover"] == "%"
        for key, definition in METRICS.items():
            assert definition.unit == _UNIT_MAP[key], key


class TestBvpsIngest:
    def test_parse_yjbb_rows_includes_bvps(self):
        from screener.ingest import parse_yjbb_rows

        entries = parse_yjbb_rows(
            [
                {
                    "股票代码": "600519",
                    "净资产收益率": 26.09,
                    "每股每股": None,
                    "每股收益": 35.57,
                    "每股净资产": 120.5,
                    "最新公告日期": "2024-10-20",
                }
            ],
            fiscal_year=2024,
            fiscal_period="Q3",
        )
        by_name = {e.metric_name: e for e in entries}
        assert by_name["bvps"].metric_value == 120.5
        assert by_name["bvps"].announcement_date is not None
        assert by_name["eps"].metric_value == 35.57

    def test_parse_yjbb_bvps_row_only_bvps(self):
        from screener.ingest import parse_yjbb_bvps_row

        entries = parse_yjbb_bvps_row(
            {"每股净资产": 8.5, "净资产收益率": 99.0, "每股收益": 3.0},
            fiscal_year=2024,
            fiscal_period="Q2",
        )
        assert [(e.metric_name, e.metric_value) for e in entries] == [("bvps", 8.5)]
        assert parse_yjbb_bvps_row({"每股净资产": None}, 2024, "Q2") == []

    async def test_ingest_marketwide_bvps_only_adds_bvps(
        self, test_session: AsyncSession, monkeypatch
    ):
        """历史期 bvps 单补：只写 bvps，不覆盖/重灌该期已有 yjbb 指标。"""
        from market.domain import FinancialMetricEntry
        from screener.ingest import ingest_marketwide_bvps, upsert_metrics

        await upsert_metrics(
            test_session,
            "600519",
            [
                FinancialMetricEntry(
                    fiscal_year=2024, fiscal_period="Q2", metric_name="roe", metric_value=20.0
                )
            ],
        )
        await test_session.flush()

        async def _raw(date: str) -> list[dict]:
            return [
                {
                    "股票代码": "600519",
                    "净资产收益率": 99.0,
                    "每股净资产": 100.0,
                    "最新公告日期": "2024-08-20",
                },
                {"股票代码": "bad", "每股净资产": 1.0},
            ]

        monkeypatch.setattr("screener.ingest.fetch_yjbb_raw", _raw)
        n = await ingest_marketwide_bvps(test_session, "20240630")
        await test_session.flush()
        assert n == 1

        rows = (
            (
                await test_session.execute(
                    select(FinancialMetric).where(FinancialMetric.ticker == "600519")
                )
            )
            .scalars()
            .all()
        )
        by_name = {r.metric_name: r.metric_value for r in rows}
        assert by_name == {"roe": 20.0, "bvps": 100.0}


class TestUpsertMetrics:
    async def test_insert_and_dedup(self, test_session: AsyncSession):
        from market.domain import FinancialMetricEntry

        entries = [
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="roe", metric_value=26.09
            ),
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="roe", metric_value=26.09
            ),  # 重复
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="gross_margin", metric_value=91.5
            ),
        ]
        n = await upsert_metrics(test_session, "600519", entries)
        await test_session.flush()

        rows = (
            (
                await test_session.execute(
                    select(FinancialMetric).where(FinancialMetric.ticker == "600519")
                )
            )
            .scalars()
            .all()
        )
        assert n == 2  # 重复的 roe 去重
        assert len(rows) == 2
        by_metric = {r.metric_name: r for r in rows}
        assert by_metric["roe"].metric_value == 26.09
        assert by_metric["roe"].metric_unit == "%"

    async def test_second_call_replaces_old_period(self, test_session: AsyncSession):
        """同 ticker 同期重复入库 → 更新而非追加（幂等）。"""
        from market.domain import FinancialMetricEntry

        e1 = [
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="roe", metric_value=20.0
            )
        ]
        e2 = [
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="roe", metric_value=26.09
            )
        ]
        await upsert_metrics(test_session, "600519", e1)
        await test_session.flush()
        await upsert_metrics(test_session, "600519", e2)
        await test_session.flush()

        rows = (
            (
                await test_session.execute(
                    select(FinancialMetric).where(FinancialMetric.ticker == "600519")
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].metric_value == 26.09

    async def test_unit_assignment(self, test_session: AsyncSession):
        """百分比指标 → '%'，金额指标 → '元'，比率 → '倍'。"""
        from market.domain import FinancialMetricEntry

        entries = [
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="roe", metric_value=26.0
            ),
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="revenue", metric_value=1e11
            ),
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q3", metric_name="current_ratio", metric_value=1.5
            ),
        ]
        await upsert_metrics(test_session, "000001", entries)
        await test_session.flush()

        rows = (
            (
                await test_session.execute(
                    select(FinancialMetric).where(FinancialMetric.ticker == "000001")
                )
            )
            .scalars()
            .all()
        )
        by_metric = {r.metric_name: r.metric_unit for r in rows}
        assert by_metric["roe"] == "%"
        assert by_metric["revenue"] == "元"
        assert by_metric["current_ratio"] == "倍"
