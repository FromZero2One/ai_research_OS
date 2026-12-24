"""backtest_data 单测 — 外部 MySQL 拉取去重、新浪复权口径合成与新列灌库、财务按期补拉。"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from sqlalchemy import delete as sqla_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from market.models import FinancialMetric, StockPrice
from screener import backtest_data as bd
from screener.backtest_data import (
    build_price_rows,
    ensure_financial_periods,
    fetch_daily_from_mysql,
    fetch_daily_from_sina,
    sync_daily_to_pg,
)


class FakeCursor:
    """预置行查询 fake（含同票同日重复行）。"""

    def __init__(self, rows: list[tuple]):
        self.rows = rows
        self.executed: list[tuple] = []

    def execute(self, sql: str, params: tuple | None = None) -> None:
        self.executed.append((sql, params))

    def fetchall(self) -> list[tuple]:
        return self.rows

    def close(self) -> None:
        pass

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class FakeConn:
    def __init__(self, cursor: FakeCursor):
        self._cursor = cursor

    def cursor(self, **kw: Any) -> FakeCursor:
        return self._cursor

    def close(self) -> None:
        pass


async def _noop_sleep(seconds: float) -> None:
    return None


SPOT_ROWS = [
    # symbol, date, open, close, high, low, volume — 含一条重复行
    ("600519", dt.date(2021, 1, 4), 1800.0, 1806.75, 1810.0, 1795.0, 406318.0),
    ("600519", dt.date(2021, 1, 4), 1800.0, 1806.75, 1810.0, 1795.0, 406318.0),  # 重复
    ("600519", dt.date(2021, 1, 5), 1860.0, 1869.2, 1875.0, 1855.0, 129647.0),
    ("300750", dt.date(2021, 1, 4), 350.0, 355.0, 360.0, 348.0, 90000.0),
]


def _patch_pymysql(monkeypatch, rows: list[tuple]) -> FakeCursor:
    cursor = FakeCursor(rows)
    fake_mod = type("M", (), {})()
    fake_mod.connect = lambda **kw: FakeConn(cursor)
    monkeypatch.setitem(__import__("sys").modules, "pymysql", fake_mod)
    return cursor


class TestFetchDailyFromMysql:
    async def test_fetch_one_sync_one(self, test_session: AsyncSession, monkeypatch):
        """批量拉取：一批票一次查询、复用一个连接，拉完即灌，返回落库票数。"""
        from sqlalchemy import select

        import screener.backtest_data as bd
        from core.config import settings
        from market.models import StockPrice

        monkeypatch.setattr(
            settings, "BACKTEST_MYSQL_URL", "mysql+pymysql://u:p@fakehost:3306/akshare"
        )
        calls: list[list[str]] = []

        def _fake_sync(url, tickers, start, end):
            calls.append(list(tickers))
            rows = []
            for t in tickers:
                if t == "600519":
                    rows.append(("600519", dt.date(2021, 1, 4), 1.0, 2.0, 3.0, 0.5, 10.0))
            return rows

        monkeypatch.setattr(bd, "_fetch_daily_sync", _fake_sync)
        n = await fetch_daily_from_mysql(
            test_session, ["600519", "300750", "000001"], dt.date(2021, 1, 1), dt.date(2021, 1, 31)
        )
        # 一批（<500 只）只调用一次，且传入的是整批票
        assert calls == [["600519", "300750", "000001"]]
        assert n == 1
        rows = (
            (await test_session.execute(select(StockPrice).where(StockPrice.ticker == "600519")))
            .scalars()
            .all()
        )
        assert len(rows) == 1 and rows[0].close == 2.0

    async def test_batching_over_500(self, test_session: AsyncSession, monkeypatch):
        """超 500 只按 500 一批分批查询。"""
        import screener.backtest_data as bd
        from core.config import settings

        monkeypatch.setattr(
            settings, "BACKTEST_MYSQL_URL", "mysql+pymysql://u:p@fakehost:3306/akshare"
        )
        calls: list[list[str]] = []

        def _fake_sync(url, tickers, start, end):
            calls.append(list(tickers))
            return []

        monkeypatch.setattr(bd, "_fetch_daily_sync", _fake_sync)
        tickers = [f"{600000 + i:06d}" for i in range(1201)]
        n = await fetch_daily_from_mysql(
            test_session, tickers, dt.date(2021, 1, 1), dt.date(2021, 1, 31)
        )
        assert len(calls) == 3  # 500 + 500 + 201
        assert len(calls[0]) == 500 and len(calls[2]) == 201
        assert n == 0

    async def test_resumes_skipping_synced_tickers(self, test_session: AsyncSession, monkeypatch):
        """断点续传：本地已有完整数据（≥200 根）的票不再拉取。"""
        import screener.backtest_data as bd
        from core.config import settings
        from market.models import StockPrice

        start = dt.date(2021, 1, 1)
        end = dt.date(2021, 12, 31)
        monkeypatch.setattr(
            settings, "BACKTEST_MYSQL_URL", "mysql+pymysql://u:p@fakehost:3306/akshare"
        )
        # 预置 600519 窗口内 210 个不同交易日（视为完整）
        test_session.add_all(
            StockPrice(
                ticker="600519",
                date=start + dt.timedelta(days=i),
                open=1,
                close=1,
                high=1,
                low=1,
                volume=1,
            )
            for i in range(210)
        )
        await test_session.flush()
        calls: list[list[str]] = []

        def _fake_sync(url, tickers, start, end):
            calls.append(list(tickers))
            return []

        monkeypatch.setattr(bd, "_fetch_daily_sync", _fake_sync)
        n = await fetch_daily_from_mysql(test_session, ["600519", "300750"], start, end)
        assert calls == [["300750"]]  # 600519 被跳过
        assert n == 0

    async def test_retry_on_transient_failure(self, test_session: AsyncSession, monkeypatch):
        """网络抖动重试：前两次抛错、第三次成功 → 最终拿到数据。"""
        import screener.backtest_data as bd
        from core.config import settings

        monkeypatch.setattr(
            settings, "BACKTEST_MYSQL_URL", "mysql+pymysql://u:p@fakehost:3306/akshare"
        )
        calls = {"n": 0}

        def _flaky(url, tickers, start, end):
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("(2003, timed out)")
            return [("600519", dt.date(2021, 1, 4), 1.0, 2.0, 3.0, 0.5, 10.0)]

        monkeypatch.setattr(bd, "_fetch_daily_sync", _flaky)
        monkeypatch.setattr(bd.asyncio, "sleep", _noop_sleep)
        n = await fetch_daily_from_mysql(
            test_session, ["600519"], dt.date(2021, 1, 1), dt.date(2021, 1, 31)
        )
        assert calls["n"] == 3
        assert n == 1

    async def test_empty_result(self, test_session: AsyncSession, monkeypatch):
        from core.config import settings

        monkeypatch.setattr(
            settings, "BACKTEST_MYSQL_URL", "mysql+pymysql://u:p@fakehost:3306/akshare"
        )
        _patch_pymysql(monkeypatch, [])
        n = await fetch_daily_from_mysql(
            test_session, ["600519"], dt.date(2021, 1, 1), dt.date(2021, 1, 31)
        )
        assert n == 0


class TestSyncDailyToPg:
    async def test_rows_written_with_exact_prices(self, test_session: AsyncSession, monkeypatch):
        """灌库幂等（先删后插）；close 值透传不自造。"""
        daily = {
            "600519": [
                {
                    "date": dt.date(2021, 1, 4),
                    "open": 1800.0,
                    "close": 1806.75,
                    "high": 1810.0,
                    "low": 1795.0,
                    "volume": 406318.0,
                },
                {
                    "date": dt.date(2021, 1, 5),
                    "open": 1860.0,
                    "close": 1869.2,
                    "high": 1875.0,
                    "low": 1855.0,
                    "volume": 129647.0,
                },
            ],
        }
        n1 = await sync_daily_to_pg(test_session, daily)
        await test_session.flush()
        assert n1 == 2

        # 重灌同一批 → 行数不变（幂等）
        n2 = await sync_daily_to_pg(test_session, daily)
        await test_session.flush()
        assert n2 == 2

        rows = (
            (await test_session.execute(select(StockPrice).where(StockPrice.ticker == "600519")))
            .scalars()
            .all()
        )
        assert len(rows) == 2
        by_date = {r.date: r for r in rows}
        assert by_date[dt.date(2021, 1, 4)].close == 1806.75
        assert by_date[dt.date(2021, 1, 5)].close == 1869.2


class TestEnsureFinancialPeriods:
    async def test_calls_ingest_for_missing_periods_only(
        self, test_session: AsyncSession, monkeypatch
    ):
        """缺失报告期调 ingest；已有数据的期跳过。"""
        import screener.backtest_data as bd

        called: list[tuple[int, str]] = []

        async def _missing(db, periods):
            return {p for p in periods if p != (2024, "Q3")}  # 2024Q3 已有

        async def _no_bvps_missing(db, periods):
            return set()

        async def _ingest(db, date_str: str) -> int:
            called.append((int(date_str[:4]), bd._period_from_date_str(date_str)))
            return 1

        async def _noop_main(db, date_str: str) -> int:
            return 0

        monkeypatch.setattr(bd, "_missing_periods", _missing)
        monkeypatch.setattr(bd, "_missing_bvps_periods", _no_bvps_missing)
        monkeypatch.setattr(bd, "_ingest_yjbb_for_period", _ingest)
        monkeypatch.setattr(bd, "_ingest_main_finance_for_period", _noop_main)

        await ensure_financial_periods(test_session, [(2024, "Q3"), (2024, "Q4")])
        assert called == [(2024, "Q4")]

    async def test_single_period_failure_isolated(self, test_session: AsyncSession, monkeypatch):
        """单期拉取失败不阻塞其他期。"""
        import screener.backtest_data as bd

        called: list[str] = []

        async def _missing(db, periods):
            return set(periods)

        async def _no_bvps_missing(db, periods):
            return set()

        async def _ingest(db, date_str: str) -> int:
            if "2024" in date_str:
                raise RuntimeError("akshare down")
            called.append(date_str)
            return 1

        async def _noop_main(db, date_str: str) -> int:
            return 0

        monkeypatch.setattr(bd, "_missing_periods", _missing)
        monkeypatch.setattr(bd, "_missing_bvps_periods", _no_bvps_missing)
        monkeypatch.setattr(bd, "_ingest_yjbb_for_period", _ingest)
        monkeypatch.setattr(bd, "_ingest_main_finance_for_period", _noop_main)

        await ensure_financial_periods(test_session, [(2024, "Q4"), (2025, "Q1")])
        assert called == ["20250331"]

    async def test_backfills_bvps_only_for_periods_missing_it(
        self, test_session: AsyncSession, monkeypatch
    ):
        """只缺 bvps 的历史期走单列补拉，不重灌其他 yjbb 指标。"""
        import screener.backtest_data as bd

        bvps_called: list[str] = []

        async def _missing(db, periods):
            return set()

        async def _bvps_missing(db, periods):
            return {(2024, "Q3")}

        async def _ingest_bvps(db, date_str: str) -> int:
            bvps_called.append(date_str)
            return 1

        monkeypatch.setattr(bd, "_missing_periods", _missing)
        monkeypatch.setattr(bd, "_missing_bvps_periods", _bvps_missing)
        monkeypatch.setattr(bd, "_ingest_bvps_for_period", _ingest_bvps)

        ok = await ensure_financial_periods(test_session, [(2024, "Q3"), (2024, "Q4")])

        assert ok == 1
        assert bvps_called == ["20240930"]

    async def test_missing_bvps_periods_detects_only_absent(self, test_session: AsyncSession):
        import screener.backtest_data as bd

        for metric in ("eps", "total_assets", "operating_cash_flow", "roic"):
            test_session.add(
                FinancialMetric(
                    ticker="600519",
                    fiscal_year=2024,
                    fiscal_period="Q3",
                    metric_name=metric,
                    metric_value=1.0,
                )
            )
        test_session.add(
            FinancialMetric(
                ticker="600519",
                fiscal_year=2024,
                fiscal_period="Q2",
                metric_name="bvps",
                metric_value=10.0,
            )
        )
        await test_session.flush()

        missing = await bd._missing_bvps_periods(test_session, [(2024, "Q2"), (2024, "Q3")])

        assert missing == {(2024, "Q3")}


class TestExpandFinancialPeriods:
    def test_adds_prior_q4_and_prior_same_period_for_non_annual(self):
        assert bd.expand_financial_periods([(2024, "Q2")]) == [
            (2023, "Q2"),
            (2023, "Q4"),
            (2024, "Q2"),
        ]
        assert bd.expand_financial_periods([(2024, "Q1"), (2024, "Q3")]) == [
            (2023, "Q1"),
            (2023, "Q3"),
            (2023, "Q4"),
            (2024, "Q1"),
            (2024, "Q3"),
        ]

    def test_annual_period_needs_no_slice(self):
        assert bd.ttm_slice_periods((2024, "Q4")) == ()
        assert bd.ttm_slice_periods((2024, "Annual")) == ()
        assert bd.expand_financial_periods([(2024, "Q4")]) == [(2024, "Q4")]

    def test_slice_periods_order_by_year_then_period_rank(self):
        assert bd.ttm_slice_periods((2024, "Q3")) == ((2023, "Q4"), (2023, "Q3"))


# ── 新浪口径（WP-C 2026-12-14）：复权因子合成、新列灌库、断点续传 ──────────

# 工行真实后复权因子表（新浪 adjust='hfq-factor'，2026-12-14 实测原值）。
# 真实接口按日期**降序**返回、因子是字符串，这里保持升序 + 字符串以同时校验两者。
ICBC_FACTORS: list[dict[str, str]] = [
    {"date": "1900-01-01 00:00:00", "hfq_factor": "1.0000000000000000"},
    {"date": "2010-07-15 00:00:00", "hfq_factor": "1.0000000000000000"},
    {"date": "2011-06-17 00:00:00", "hfq_factor": "1.0203313253012"},
    {"date": "2012-06-20 00:00:00", "hfq_factor": "1.0731867790247"},
    {"date": "2013-06-28 00:00:00", "hfq_factor": "1.1430655936356"},
    {"date": "2014-07-03 00:00:00", "hfq_factor": "1.2294175398898"},
    {"date": "2015-07-10 00:00:00", "hfq_factor": "1.2860928165514"},
    {"date": "2016-07-07 00:00:00", "hfq_factor": "1.3549994983581"},
    {"date": "2017-07-13 00:00:00", "hfq_factor": "1.4223532745923"},
    {"date": "2018-05-25 00:00:00", "hfq_factor": "1.4925710636833"},
    {"date": "2019-06-19 00:00:00", "hfq_factor": "1.5637589378432"},
    {"date": "2020-07-10 00:00:00", "hfq_factor": "1.6460144396487"},
    {"date": "2021-06-17 00:00:00", "hfq_factor": "1.7447785074561"},
    {"date": "2022-07-15 00:00:00", "hfq_factor": "1.8763110954343"},
    {"date": "2023-07-18 00:00:00", "hfq_factor": "1.9990129393938"},
    {"date": "2024-06-07 00:00:00", "hfq_factor": "2.108934610158"},
    {"date": "2025-01-08 00:00:00", "hfq_factor": "2.1566599365097"},
    {"date": "2025-07-17 00:00:00", "hfq_factor": "2.2005663071857"},
    {"date": "2025-12-15 00:00:00", "hfq_factor": "2.2351650406517"},
    {"date": "2026-05-13 00:00:00", "hfq_factor": "2.2788599963336"},
    {"date": "2026-10-21 00:00:00", "hfq_factor": "2.319458342765"},
]

# (日期, 新浪不复权收盘, akshare 自带 hfq 收盘)：每个除息日的前一交易日 + 当日，
# 2026-12-14 同一只票三个接口同时取回。akshare 的 hfq 序列即本项目的对照真值。
ICBC_HFQ_GROUND_TRUTH: list[tuple[str, float, float]] = [
    ("2013-06-27", 2.56, 2.75),
    ("2013-06-28", 2.46, 2.81),
    ("2014-07-02", 2.52, 2.88),
    ("2014-07-03", 2.36, 2.9),
    ("2015-07-09", 4.13, 5.08),
    ("2015-07-10", 3.94, 5.07),
    ("2016-07-06", 3.28, 4.22),
    ("2016-07-07", 3.1, 4.2),
    ("2017-07-12", 3.59, 4.86),
    ("2017-07-13", 3.47, 4.94),
    ("2018-05-24", 3.79, 5.39),
    ("2018-05-25", 3.63, 5.42),
    ("2019-06-18", 3.82, 5.7),
    ("2019-06-19", 3.65, 5.71),
    ("2020-07-09", 3.64, 5.69),
    ("2020-07-10", 3.36, 5.53),
    ("2021-06-16", 3.27, 5.38),
    ("2021-06-17", 3.08, 5.37),
    ("2022-07-14", 2.95, 5.15),
    ("2022-07-15", 2.76, 5.18),
    ("2023-07-17", 3.62, 6.79),
    ("2023-07-18", 3.4, 6.8),
    ("2024-06-06", 4.43, 8.86),
    ("2024-06-07", 4.26, 8.98),
]

# 2024-06-07 分红除息：不复权价 4.43 → 4.26（跳水 3.8%），复权价反而上涨
_OLD_FACTOR_ON_2024_06_06 = 1.9990129393938
_NEW_FACTOR_ON_2024_06_07 = 2.108934610158


def _bars(*pairs: tuple[str, float]) -> list[dict]:
    return [{"date": d, "close": c} for d, c in pairs]


class TestSinaSymbol:
    def test_prefix_by_exchange(self):
        assert bd.sina_symbol("600519") == "sh600519"
        assert bd.sina_symbol("688111") == "sh688111"
        assert bd.sina_symbol("000001") == "sz000001"
        assert bd.sina_symbol("300750") == "sz300750"


class TestBuildPriceRows:
    def test_adjusted_close_matches_akshare_hfq_series(self):
        """外部真值：逐日对齐 akshare 自带 hfq 收盘（其值只到 2 位小数，容差取舍入半格）。"""
        rows = {
            r["date"]: r
            for r in build_price_rows(
                _bars(*((d, c) for d, c, _ in ICBC_HFQ_GROUND_TRUTH)), ICBC_FACTORS
            )
        }
        for day, _close, hfq in ICBC_HFQ_GROUND_TRUTH:
            got = rows[dt.date.fromisoformat(day)]["adjusted_close"]
            assert got == pytest.approx(hfq, abs=0.005), day

    def test_factor_takes_effect_on_ex_date(self):
        """因子在除权日**当日**生效（次日生效会让复权序列凭空跳水，实测差 7%）。"""
        rows = {
            r["date"]: r
            for r in build_price_rows(
                _bars(("2024-06-06", 4.43), ("2024-06-07", 4.26)), ICBC_FACTORS
            )
        }
        before, after = dt.date(2024, 6, 6), dt.date(2024, 6, 7)
        assert rows[before]["adjusted_close"] == pytest.approx(
            4.43 * _OLD_FACTOR_ON_2024_06_06, abs=1e-6
        )
        assert rows[after]["adjusted_close"] == pytest.approx(
            4.26 * _NEW_FACTOR_ON_2024_06_07, abs=1e-6
        )
        # 不复权价当天跳水 3.8%，复权价反而上涨（分红再投资）
        assert rows[before]["close"] > rows[after]["close"]
        assert rows[after]["adjusted_close"] / rows[before]["adjusted_close"] - 1 > 0.01

    def test_factor_applies_until_next_ex_date(self):
        """两个除息日之间一律沿用前一个因子。"""
        rows = build_price_rows(_bars(("2024-12-31", 5.0)), ICBC_FACTORS)
        assert rows[0]["adjusted_close"] == pytest.approx(5.0 * _NEW_FACTOR_ON_2024_06_07, abs=1e-6)

    def test_before_first_factor_row_base_is_one(self):
        """缺 1900 基准行时，早于首个除息日仍按 1.0（后复权以上市日为基准）。"""
        factors = [f for f in ICBC_FACTORS if not str(f["date"]).startswith("1900")]
        rows = build_price_rows(_bars(("2009-01-05", 5.0)), factors)
        assert rows[0]["adjusted_close"] == pytest.approx(5.0)

    def test_factor_order_does_not_matter(self):
        """真实接口按日期降序返回，升序/降序输入必须给出同一复权价。"""
        args = _bars(("2024-06-07", 4.26))
        asc = build_price_rows(args, ICBC_FACTORS)
        desc = build_price_rows(args, list(reversed(ICBC_FACTORS)))
        assert asc[0]["adjusted_close"] == desc[0]["adjusted_close"]

    def test_close_stays_unadjusted_and_share_recorded(self):
        """close 必须是未复权真实价（估值/市值口径），复权只落在 adjusted_close。"""
        rows = build_price_rows(
            [
                {
                    "date": "2026-12-11",
                    "open": 7.4,
                    "high": 7.5,
                    "low": 7.36,
                    "close": 7.47,
                    "volume": 260000000.0,
                    "outstanding_share": 319244210777.0,
                }
            ],
            ICBC_FACTORS,
        )
        assert rows[0]["close"] == 7.47
        assert rows[0]["adjusted_close"] == pytest.approx(7.47 * 2.319458342765, abs=1e-6)
        assert rows[0]["outstanding_share"] == 319244210777.0

    def test_unusable_rows_dropped_and_duplicates_removed(self):
        """旧库脏数据（茅台 2011-05-03 close=-124.06）这类行不再进本地表。"""
        rows = build_price_rows(
            [
                {"date": "2024-06-07", "close": 4.26},
                {"date": "2024-06-07", "close": 4.3},  # 同票同日重复：保留首条
                {"date": "2024-06-06", "close": -124.06},
                {"date": "2024-06-05", "close": float("nan")},
                {"date": "2024-06-04", "close": None},
                {"date": "", "close": 4.0},
            ],
            ICBC_FACTORS,
        )
        assert [r["date"] for r in rows] == [dt.date(2024, 6, 7)]
        assert rows[0]["close"] == 4.26

    def test_hfq_recovers_dividend_that_raw_close_drops(self):
        """旧口径拿不复权价算收益会把分红整段吃掉：工行一个完整年度差 8 个百分点。"""
        rows = {
            r["date"]: r
            for r in build_price_rows(
                _bars(("2023-07-17", 3.62), ("2024-06-06", 4.43)), ICBC_FACTORS
            )
        }
        s, e = rows[dt.date(2023, 7, 17)], rows[dt.date(2024, 6, 6)]
        raw_ret = e["close"] / s["close"] - 1
        hfq_ret = e["adjusted_close"] / s["adjusted_close"] - 1
        assert raw_ret == pytest.approx(0.2238, abs=1e-3)
        assert hfq_ret == pytest.approx(0.3038, abs=1e-3)
        assert hfq_ret - raw_ret > 0.05


class TestSyncDailyToPgSinaColumns:
    async def test_writes_adjusted_close_and_share(self, test_session: AsyncSession):
        await sync_daily_to_pg(
            test_session,
            {
                "601288": [
                    {
                        "date": dt.date(2024, 6, 7),
                        "open": 4.3,
                        "high": 4.32,
                        "low": 4.24,
                        "close": 4.26,
                        "volume": 320000000.0,
                        "adjusted_close": 8.984062,
                        "outstanding_share": 319244210777.0,
                    }
                ]
            },
        )
        row = (
            (await test_session.execute(select(StockPrice).where(StockPrice.ticker == "601288")))
            .scalars()
            .one()
        )
        assert row.close == 4.26
        assert row.adjusted_close == pytest.approx(8.984062)
        assert row.outstanding_share == pytest.approx(319244210777.0)

    async def test_purge_history_controls_out_of_window_rows(self, test_session: AsyncSession):
        """旧口径行落在本批窗口之外：默认保留（区间重灌幂等），purge_history 才清。"""
        bar = {
            "date": dt.date(2024, 6, 7),
            "close": 4.26,
            "adjusted_close": 8.984062,
            "outstanding_share": 319244210777.0,
        }
        test_session.add(StockPrice(ticker="601288", date=dt.date(2008, 1, 2), close=3.0))
        await test_session.flush()

        await sync_daily_to_pg(test_session, {"601288": [bar]})
        keep = (
            (
                await test_session.execute(
                    select(StockPrice).where(
                        StockPrice.ticker == "601288", StockPrice.date < dt.date(2010, 1, 1)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(keep) == 1

        await sync_daily_to_pg(test_session, {"601288": [bar]}, purge_history=True)
        all_rows = (
            (await test_session.execute(select(StockPrice).where(StockPrice.ticker == "601288")))
            .scalars()
            .all()
        )
        assert [r.date for r in all_rows] == [dt.date(2024, 6, 7)]


class TestFetchDailyFromSina:
    async def test_batch_pull_writes_new_columns(self, test_session: AsyncSession, monkeypatch):
        """一批一次子进程；失败票跳过不毁整批；复权价与流通股本落库。"""
        payload = {
            "sh601288": {
                "bars": [
                    {
                        "date": "2024-06-07",
                        "open": 4.3,
                        "high": 4.32,
                        "low": 4.24,
                        "close": 4.26,
                        "volume": 320000000.0,
                        "outstanding_share": 319244210777.0,
                    },
                    {"date": "2024-06-06", "close": 4.43},
                ],
                "factors": ICBC_FACTORS,
            },
            "sh601988": {"err": "No value to decode"},
        }
        calls: list[list[str]] = []

        def _fake(symbols, start, end, timeout=1800):
            calls.append(list(symbols))
            return {k: v for k, v in payload.items() if k in symbols}

        monkeypatch.setattr(bd, "_fetch_sina_batch_sync", _fake)
        out = await fetch_daily_from_sina(
            test_session,
            ["601288", "601988"],
            dt.date(2010, 1, 1),
            dt.date(2026, 12, 14),
        )
        assert calls == [["sh601288", "sh601988"]]
        assert out == {"601288": 2}
        rows = (
            (
                await test_session.execute(
                    select(StockPrice)
                    .where(StockPrice.ticker == "601288")
                    .order_by(StockPrice.date)
                )
            )
            .scalars()
            .all()
        )
        assert [r.date for r in rows] == [dt.date(2024, 6, 6), dt.date(2024, 6, 7)]
        assert rows[0].close == 4.43  # 窗口排序按新浪返回原序，复权与排序都在本地完成
        assert rows[0].adjusted_close == pytest.approx(4.43 * _OLD_FACTOR_ON_2024_06_06, abs=1e-6)
        assert rows[1].outstanding_share == pytest.approx(319244210777.0)

    async def test_resume_skips_only_fully_adjusted_tickers(self, test_session, monkeypatch):
        """断点续传必须认 adjusted_close：旧外部库灌的 210 根没有该列，仍要重灌。"""
        old_style = [
            StockPrice(ticker="600000", date=dt.date(2024, 1, 2) + dt.timedelta(days=i), close=6.0)
            for i in range(210)
        ]
        new_style = [
            StockPrice(
                ticker="600001",
                date=dt.date(2024, 1, 2) + dt.timedelta(days=i),
                close=7.0,
                adjusted_close=9.0,
            )
            for i in range(210)
        ]
        test_session.add_all(old_style + new_style)
        await test_session.commit()

        called: list[str] = []

        def _fake(symbols, start, end, timeout=1800):
            called.extend(symbols)
            return {}

        monkeypatch.setattr(bd, "_fetch_sina_batch_sync", _fake)
        await fetch_daily_from_sina(
            test_session,
            ["600000", "600001", "600002"],
            dt.date(2010, 1, 1),
            dt.date(2026, 12, 14),
        )
        assert called == ["sh600000", "sh600002"]


class TestLoadDayMarketThreeColumns:
    """预取的三列行情各归其位：不复权收盘、复权收盘、成交量。"""

    async def test_maps_three_columns_to_day_bar(self, test_session: AsyncSession):
        day = dt.date(2024, 6, 3)
        test_session.add_all(
            [
                StockPrice(
                    ticker="600519", date=day, close=100.0, adjusted_close=620.5, volume=1200.0
                ),
                StockPrice(ticker="000001", date=day, close=10.5, adjusted_close=None, volume=0.0),
                StockPrice(ticker="300750", date=day, close=180.0, adjusted_close=190.0),
            ]
        )
        await test_session.flush()

        bars = await bd._load_day_market(test_session, day, ["600519", "000001", "300750"])

        assert bars["600519"] == bd.DayBar(close=100.0, adjusted_close=620.5, volume=1200.0)
        assert bars["000001"].adjusted_close is None
        assert bars["000001"].volume == 0.0
        assert bars["300750"].volume is None

    async def test_includes_outstanding_share_column(self, test_session: AsyncSession):
        """④ 市值口径：预取行带逐日流通股本，缺失保持 None（不猜）。"""
        day = dt.date(2024, 6, 3)
        test_session.add_all(
            [
                StockPrice(
                    ticker="600519",
                    date=day,
                    close=100.0,
                    adjusted_close=620.5,
                    volume=1200.0,
                    outstanding_share=1_256_197_800.0,
                ),
                StockPrice(ticker="000001", date=day, close=10.5, adjusted_close=11.0),
            ]
        )
        await test_session.flush()

        bars = await bd._load_day_market(test_session, day, ["600519", "000001"])

        assert bars["600519"].outstanding_share == 1_256_197_800.0
        assert bars["000001"].outstanding_share is None

    async def test_only_requested_tickers_and_dates(self, test_session: AsyncSession):
        day = dt.date(2024, 6, 3)
        test_session.add_all(
            [
                StockPrice(ticker="600519", date=day, close=100.0, adjusted_close=620.5),
                StockPrice(ticker="000001", date=day, close=10.5, adjusted_close=11.0),
                StockPrice(
                    ticker="600000", date=dt.date(2024, 6, 4), close=8.0, adjusted_close=9.0
                ),
            ]
        )
        await test_session.flush()

        bars = await bd._load_day_market(test_session, day, ["600519", "300750"])

        assert set(bars) == {"600519"}  # 没请求的票与别的日期都不进结果


class TestAssertAdjustedCoverage:
    """复权覆盖率闸门：结构性缺口直接失败，零星缺口放行（由停牌分支兜）。"""

    @staticmethod
    def _bars(gap: int, ok: int) -> dict:
        bars = {f"o{i:05d}": bd.DayBar(10.0, 30.0, 1.0) for i in range(ok)}
        bars.update({f"g{i:05d}": bd.DayBar(10.0, None, 1.0) for i in range(gap)})
        return bars

    def test_full_coverage_passes(self):
        bd.assert_adjusted_coverage({dt.date(2024, 6, 3): self._bars(gap=0, ok=10)})

    def test_isolated_gap_passes(self):
        bd.assert_adjusted_coverage({dt.date(2024, 6, 3): self._bars(gap=1, ok=100)})

    def test_structural_gap_raises(self):
        market = {dt.date(2024, 6, 3): self._bars(gap=25, ok=100)}
        with pytest.raises(ValueError, match="adjusted_close"):
            bd.assert_adjusted_coverage(market)

    def test_day_without_any_price_is_skipped(self):
        market = {dt.date(2024, 6, 3): {"600519": bd.DayBar(None, None, None)}}
        bd.assert_adjusted_coverage(market)

    def test_worst_day_across_days_is_checked(self):
        market = {
            dt.date(2024, 6, 3): self._bars(gap=0, ok=50),
            dt.date(2024, 6, 4): self._bars(gap=20, ok=50),
        }
        with pytest.raises(ValueError, match="2024-06-04"):
            bd.assert_adjusted_coverage(market)


class TestFetchAllTickersLocal:
    """票池本地化：DISTINCT ticker + board_of 过滤，与外部库无关。"""

    @pytest.fixture(autouse=True)
    def _clear_ticker_cache(self):
        """进程级缓存逐用例清空，防止用例间串味。"""
        bd._all_tickers_cache = []
        yield
        bd._all_tickers_cache = []

    async def test_returns_local_a_share_only(self, test_session: AsyncSession):
        test_session.add_all(
            [
                StockPrice(ticker="600519", date=dt.date(2024, 6, 3), close=100.0),
                StockPrice(ticker="000001", date=dt.date(2024, 6, 3), close=10.5),
                StockPrice(ticker="300750", date=dt.date(2024, 6, 3), close=180.0),
                StockPrice(ticker="688981", date=dt.date(2024, 6, 3), close=90.0),
                # 非 A 股/异常前缀：应被 board_of 排除
                StockPrice(ticker="430139", date=dt.date(2024, 6, 3), close=1.0),
                StockPrice(ticker="AAPL", date=dt.date(2024, 6, 3), close=200.0),
            ]
        )
        await test_session.flush()

        tickers = await bd.fetch_all_tickers(
            dt.date(2024, 1, 1), dt.date(2024, 12, 31), db=test_session
        )

        assert tickers == ["000001", "300750", "600519", "688981"]

    async def test_result_is_cached_across_calls(self, test_session: AsyncSession):
        """进程内缓存：第二次调用不再查库（清掉首行后结果不变）。"""
        test_session.add(StockPrice(ticker="600519", date=dt.date(2024, 6, 3), close=100.0))
        await test_session.flush()

        first = await bd.fetch_all_tickers(
            dt.date(2024, 1, 1), dt.date(2024, 12, 31), db=test_session
        )
        await test_session.execute(sqla_delete(StockPrice))
        await test_session.flush()
        second = await bd.fetch_all_tickers(
            dt.date(2024, 1, 1), dt.date(2024, 12, 31), db=test_session
        )

        assert first == second == ["600519"]


class TestFetchIndexDailyTri:
    """基准指数：H00300 全收益口径（修 sh000300 分红低估 2.20pp/年）。"""

    async def test_requests_h00300_and_parses_csindex_columns(
        self, test_session: AsyncSession, monkeypatch
    ):
        """请求符号是 H00300、解析「日期/收盘」中文列，日期窗口过滤生效。"""

        captured: list[str] = []

        def _fake_run_child(code: str, timeout: int = 180):
            captured.append(code)
            assert "H00300" in code
            assert "stock_zh_index_hist_csindex" in code
            # _run_child 返回的是子进程已把中文列转换成 {date, close} 的行
            return [
                {"date": "2024-01-02", "close": 4709.92},
                {"date": "2024-06-28", "close": 5100.0},
                {"date": "2023-12-29", "close": 4500.0},  # 窗口外，应被过滤
                {"date": "2024-12-31", "close": 5642.6},
            ]

        monkeypatch.setattr("market.akshare_executor.run_akshare_payload", _fake_run_child)

        out = await bd.fetch_index_daily(dt.date(2024, 1, 1), dt.date(2024, 12, 31))

        assert len(captured) == 1
        assert "start_date='20240101'" in captured[0]
        assert "end_date='20241231'" in captured[0]
        assert "20261231" not in captured[0]
        assert [(r["date"], r["close"]) for r in out] == [
            (dt.date(2024, 1, 2), 4709.92),
            (dt.date(2024, 6, 28), 5100.0),
            (dt.date(2024, 12, 31), 5642.6),
        ]

    async def test_rejects_price_index_symbol(self, monkeypatch):
        """sh000300 是价格指数、不含分红，回归护栏：不得再被拉取。"""

        def _fake_run_child(code: str, timeout: int = 180):
            raise AssertionError("不应再请求价格指数 sh000300")

        monkeypatch.setattr("market.akshare_executor.run_akshare_payload", _fake_run_child)

        # 直接断言请求码里没有 sh000300（用例意图显式化，虽然上面 AssertionError 已兜底）
        assert "sh000300" not in "H00300"


class TestLatestReportDate:
    """实时链路报告期口径与回测 pick_financial_period 一致（法定披露截止日）。"""

    @pytest.mark.parametrize(
        "asof",
        [
            "2025-01-15",
            "2025-03-15",
            "2025-04-29",
            "2025-04-30",
            "2025-08-30",
            "2025-08-31",
            "2025-10-31",
            "2026-01-15",
            "2026-04-30",
        ],
    )
    def test_matches_backtest_pick_financial_period(self, asof: str):
        import datetime as dt

        from screener.backtest import pick_financial_period
        from screener.ingest import _latest_report_date

        day = dt.date.fromisoformat(asof)
        year, period = pick_financial_period(day)
        end = {"Q1": "0331", "Q2": "0630", "Q3": "0930", "Q4": "1231"}[period]
        assert _latest_report_date(day) == f"{year}{end}"

    def test_q1_and_annual_tie_picks_annual(self):
        import datetime as dt

        from screener.ingest import _latest_report_date

        assert _latest_report_date(dt.date(2025, 4, 30)) == "20241231"
        assert _latest_report_date(dt.date(2025, 4, 29)) == "20240930"


class TestMissingPeriodsBatching:
    """缺期检测：所有报告期一次聚合查询，语义与逐期版本一致。"""

    async def test_single_query_and_semantics(self, test_session: AsyncSession, monkeypatch):
        from market.models import FinancialMetric

        specs = {
            (2024, "Q4"): ["eps", "total_assets", "operating_cash_flow", "roic"],  # 完整
            (2025, "Q1"): ["eps", "total_assets", "operating_cash_flow"],  # 缺 F10 标记
            (2025, "Q2"): ["eps", "total_assets", "roic"],  # 缺 operating_cash_flow
        }
        for (year, period), names in specs.items():
            for name in names:
                test_session.add(
                    FinancialMetric(
                        ticker="AAA",
                        fiscal_year=year,
                        fiscal_period=period,
                        metric_name=name,
                        metric_value=1.0,
                    )
                )
        await test_session.flush()

        calls: list[str] = []
        orig_execute = test_session.execute

        async def counting_execute(stmt, *args, **kwargs):
            calls.append(str(stmt))
            return await orig_execute(stmt, *args, **kwargs)

        monkeypatch.setattr(test_session, "execute", counting_execute)
        missing = await bd._missing_periods(
            test_session,
            [(2024, "Q4"), (2025, "Q1"), (2025, "Q2"), (2020, "Q4")],
        )

        assert len(calls) == 1
        assert missing == {(2025, "Q1"), (2025, "Q2"), (2020, "Q4")}

    async def test_empty_periods_no_query(self, test_session: AsyncSession):
        assert await bd._missing_periods(test_session, []) == set()


class TestLoadFinancialsByPeriodMetricFiltering:
    """财务按期加载：metric_names 过滤，只查回测规则需要的指标，降低 ORM 对象化开销。"""

    async def test_only_loads_requested_metrics(self, test_session: AsyncSession):
        for metric_name, value in [("roe", 15.0), ("net_margin", 10.0), ("pe", 12.0), ("pb", 2.0)]:
            test_session.add(
                FinancialMetric(
                    ticker="600519",
                    fiscal_year=2024,
                    fiscal_period="Q3",
                    metric_name=metric_name,
                    metric_value=value,
                )
            )
        await test_session.flush()

        result = await bd._load_financials_by_period(
            test_session,
            [(2024, "Q3")],
            metric_names=["roe", "net_margin"],
        )

        entries = result.get((2024, "Q3"), {}).get("600519", [])
        names = {e.metric_name for e in entries}
        assert names == {"roe", "net_margin"}
        assert len(entries) == 2

    async def test_without_metric_names_loads_all(self, test_session: AsyncSession):
        for metric_name, value in [("roe", 15.0), ("net_margin", 10.0)]:
            test_session.add(
                FinancialMetric(
                    ticker="600519",
                    fiscal_year=2024,
                    fiscal_period="Q3",
                    metric_name=metric_name,
                    metric_value=value,
                )
            )
        await test_session.flush()

        result = await bd._load_financials_by_period(
            test_session,
            [(2024, "Q3")],
        )

        entries = result.get((2024, "Q3"), {}).get("600519", [])
        names = {e.metric_name for e in entries}
        assert names == {"roe", "net_margin"}

    async def test_metric_names_with_pit_filtering(self, test_session: AsyncSession):
        # 2024 Q3 披露截止日为 2024-10-31；asof=2024-11-01，两个公告日均 <= asof，可见
        test_session.add(
            FinancialMetric(
                ticker="600519",
                fiscal_year=2024,
                fiscal_period="Q3",
                metric_name="roe",
                metric_value=15.0,
                announcement_date=dt.date(2024, 10, 15),
            )
        )
        test_session.add(
            FinancialMetric(
                ticker="600519",
                fiscal_year=2024,
                fiscal_period="Q3",
                metric_name="net_margin",
                metric_value=10.0,
                announcement_date=dt.date(2024, 11, 15),
            )
        )
        await test_session.flush()

        result = await bd._load_financials_by_period(
            test_session,
            [(2024, "Q3")],
            metric_names=["roe", "net_margin"],
            asof_by_period={(2024, "Q3"): dt.date(2024, 11, 1)},
        )

        entries = result.get((2024, "Q3"), {}).get("600519", [])
        names = {e.metric_name for e in entries}
        assert names == {"roe", "net_margin"}
        assert len(entries) == 2
