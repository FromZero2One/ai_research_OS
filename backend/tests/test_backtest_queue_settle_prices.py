"""回测结算价口径单测 — 估值取不复权 close、算收益取 adjusted_close，两者不可混。

2026-12-15 接线：价表 close 改成不复权真实成交价后，同一次预取要同时喂估值快照和
买卖结算两条口径；取错列不会报错，只会静默错出一个复权因子倍数（10 送 10 会被读成
腰斩）。这里锁住两条取数口的分工与「复权价缺失不回落不复权价」这条底线。

run_backtest_queue.py 在 tools/ 下且 tools 不是包，只能按文件路径加载。
"""

from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path

import pytest

from screener import backtest
from screener.backtest_data import DayBar

_MODULE_PATH = Path(__file__).resolve().parent.parent / "tools" / "run_backtest_queue.py"
_spec = importlib.util.spec_from_file_location("run_backtest_queue_under_test", _MODULE_PATH)
rbq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rbq)

BUY = dt.date(2024, 1, 2)
SELL = dt.date(2024, 7, 1)


def _shared(market_by_date: dict) -> rbq.SharedData:
    return rbq.SharedData(
        start=BUY,
        end=SELL,
        tickers=["600000"],
        rebalance_dates=[BUY],
        last_trade_date=SELL,
        financials_by_period={},
        industry_map={},
        industry_history={},
        listings={},
        bond_yields=[],
        bench=[],
        market_by_date=market_by_date,
    )


class TestSettlePriceSplit:
    """day_closes（估值）与 day_settle_prices（收益）的分工。"""

    def test_split_halves_raw_close_but_settle_series_stays_continuous(self):
        """10 送 10：不复权收盘腰斩、复权收盘连续 → 期收益是 +2.5% 而不是 -50%。"""
        shared = _shared(
            {
                BUY: {"600000": DayBar(close=20.0, adjusted_close=40.0, volume=1e6)},
                SELL: {"600000": DayBar(close=10.0, adjusted_close=41.0, volume=1e6)},
            }
        )

        # 估值口径照旧用不复权价（市值 = 不复权收盘 × 股本，不能被复权因子放大）
        assert shared.day_closes(BUY, ["600000"]) == {"600000": 20.0}
        assert shared.day_closes(SELL, ["600000"]) == {"600000": 10.0}

        holdings = backtest.compute_holding_returns(
            [{"ticker": "600000"}],
            shared.day_settle_prices(BUY, ["600000"]),
            shared.day_settle_prices(SELL, ["600000"]),
        )

        assert holdings[0]["buy"] == 40.0
        assert holdings[0]["return"] == pytest.approx(0.025)
        assert holdings[0]["suspended"] is False

    def test_missing_adjusted_price_does_not_fall_back_to_close(self):
        """结算日复权价缺失 → 不回落不复权 close，按停牌记账（收益 0）。"""
        shared = _shared(
            {
                BUY: {"600000": DayBar(close=20.0, adjusted_close=40.0, volume=1e6)},
                SELL: {"600000": DayBar(close=10.0, adjusted_close=None, volume=1e6)},
            }
        )

        assert shared.day_settle_prices(SELL, ["600000"]) == {}
        holdings = backtest.compute_holding_returns(
            [{"ticker": "600000"}],
            shared.day_settle_prices(BUY, ["600000"]),
            shared.day_settle_prices(SELL, ["600000"]),
        )

        assert holdings[0]["return"] == 0.0
        assert holdings[0]["suspended"] is True
        # 估值侧不受复权缺口影响
        assert shared.day_closes(SELL, ["600000"]) == {"600000": 10.0}

    def test_without_ticker_filter_returns_all_available(self):
        shared = _shared(
            {
                BUY: {
                    "600000": DayBar(close=20.0, adjusted_close=40.0, volume=1e6),
                    "600001": DayBar(close=5.0, adjusted_close=None, volume=None),
                }
            }
        )

        assert shared.day_settle_prices(BUY) == {"600000": 40.0}
        assert shared.day_closes(BUY) == {"600000": 20.0, "600001": 5.0}

    def test_day_volumes_reads_volume_not_price(self):
        shared = _shared({BUY: {"600000": DayBar(close=20.0, adjusted_close=40.0, volume=0.0)}})

        assert shared.day_volumes(BUY, ["600000"]) == {"600000": 0.0}
        assert shared.day_volumes(SELL, ["600000"]) == {"600000": None}


class TestMarketCapUsesDailyFloatShares:
    """④ 市值 = 当日不复权收盘 × 当日流通股本（零前视），不用任何快照股本。"""

    @staticmethod
    def _shared(market_by_date: dict) -> rbq.SharedData:
        return rbq.SharedData(
            start=BUY,
            end=SELL,
            tickers=["600000"],
            rebalance_dates=[BUY],
            last_trade_date=SELL,
            financials_by_period={},
            industry_map={},
            industry_history={},
            listings={},
            bond_yields=[],
            bench=[],
            market_by_date=market_by_date,
        )

    @staticmethod
    def _snapshot_row(shared, day: dt.date) -> dict:
        bars = shared.market_by_date.get(day, {})
        closes = shared.day_closes(day)
        out = {}
        for t, close in closes.items():
            osh = bars.get(t).outstanding_share if t in bars else None
            out[t] = {"price": close, "market_cap": close * osh if osh else None}
        return out

    def test_market_cap_follows_share_change_on_same_day(self):
        """10 送 10 当日：close 腰斩、股本翻倍 → 市值不变（复权价口径不会误判）。"""
        shared = self._shared(
            {
                BUY: {
                    "600000": DayBar(
                        close=20.0, adjusted_close=40.0, volume=1e6, outstanding_share=1e9
                    )
                },
                SELL: {
                    "600000": DayBar(
                        close=10.0, adjusted_close=41.0, volume=2e6, outstanding_share=2e9
                    )
                },
            }
        )

        before = self._snapshot_row(shared, BUY)["600000"]
        after = self._snapshot_row(shared, SELL)["600000"]

        assert before["market_cap"] == pytest.approx(20.0 * 1e9)
        assert after["market_cap"] == pytest.approx(10.0 * 2e9)
        assert after["market_cap"] == pytest.approx(before["market_cap"])

    def test_market_cap_none_when_float_shares_missing(self):
        """股本缺失（如日更回填前的空档）→ market_cap=None，走 missing_data_policy。"""
        shared = self._shared(
            {BUY: {"600000": DayBar(close=20.0, adjusted_close=40.0, volume=1e6)}}
        )

        row = self._snapshot_row(shared, BUY)["600000"]

        assert row["market_cap"] is None
        assert row["price"] == 20.0


class TestStartGate:
    """起始日闸门：新浪源在 2010-08 前只有 33% 票，更早窗口拒绝计算。"""

    @pytest.mark.asyncio
    async def test_start_before_2010_09_raises_before_any_db_access(self):
        """闸门必须在任何 DB 访问之前 raise（假 session 应保持零调用）。"""

        class _Boom:
            async def execute(self, *a, **k):
                raise AssertionError("闸门应在 DB 访问前生效")

        with pytest.raises(ValueError, match="2010-09-01"):
            await rbq.prepare_shared_data(_Boom(), dt.date(2010, 1, 4), dt.date(2024, 12, 31))

    @pytest.mark.asyncio
    async def test_start_at_2010_09_passes_gate_reaches_db(self):
        """起始日正好 2010-09-01 → 通过闸门走到 DB 段（用触达标志验证，不 mock 链路）。"""

        touched: list[str] = []

        class _Probe:
            async def execute(self, *a, **k):
                touched.append("db")
                raise RuntimeError("已通过闸门，后续链路未 mock，直接停")

        with pytest.raises(RuntimeError, match="已通过闸门"):
            await rbq.prepare_shared_data(_Probe(), dt.date(2010, 9, 1), dt.date(2024, 12, 31))
        assert touched == ["db"]


class TestSnapshotMarketFields:
    """快照行市值口径：market_cap=总市值(close×总股本)，float_market_cap=流通市值(close×流通股本)。"""

    @staticmethod
    def _fin(ni: float, eps: float) -> list:
        from market.domain import FinancialMetricEntry

        return [
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q4", metric_name="net_income", metric_value=ni
            ),
            FinancialMetricEntry(
                fiscal_year=2024, fiscal_period="Q4", metric_name="eps", metric_value=eps
            ),
        ]

    def test_total_and_float_market_cap_and_turnover(self):
        bar = DayBar(close=20.0, adjusted_close=40.0, volume=5e6, outstanding_share=1e9)
        fin = self._fin(ni=2e10, eps=10.0)  # 总股本 = 2e10 / 10 = 2e9

        market_cap, float_cap, turnover = rbq._snapshot_market_fields(bar, fin)

        assert market_cap == pytest.approx(4e10)  # 20 × 2e9（总市值）
        assert float_cap == pytest.approx(2e10)  # 20 × 1e9（流通市值）
        assert turnover == pytest.approx(0.5)  # 5e6 / 1e9 × 100

    def test_missing_eps_gives_none_total_cap(self):
        bar = DayBar(close=20.0, adjusted_close=40.0, volume=5e6, outstanding_share=1e9)

        market_cap, float_cap, turnover = rbq._snapshot_market_fields(bar, [])

        assert market_cap is None  # 不猜总股本
        assert float_cap == pytest.approx(2e10)
        assert turnover == pytest.approx(0.5)

    def test_eps_zero_gives_none_total_cap(self):
        bar = DayBar(close=20.0, adjusted_close=40.0, volume=5e6, outstanding_share=1e9)

        market_cap, _float_cap, _turnover = rbq._snapshot_market_fields(
            bar, self._fin(ni=2e10, eps=0.0)
        )

        assert market_cap is None

    def test_missing_share_returns_none(self):
        bar = DayBar(close=20.0, adjusted_close=40.0, volume=5e6)

        assert rbq._snapshot_market_fields(bar) == (None, None, None)
        assert rbq._snapshot_market_fields(None) == (None, None, None)

    def test_zero_volume_gives_none_turnover(self):
        bar = DayBar(close=20.0, adjusted_close=40.0, volume=0.0, outstanding_share=1e9)

        market_cap, float_cap, turnover = rbq._snapshot_market_fields(
            bar, self._fin(ni=2e10, eps=10.0)
        )

        assert market_cap == pytest.approx(4e10)
        assert float_cap == pytest.approx(2e10)
        assert turnover is None


class TestApplyHygiene:
    """3a：回测选股前卫生过滤与实盘 pool.hygiene_reason 同口径。"""

    def test_filters_suspended_low_liquidity_small_cap(self):
        rows = [
            {
                "ticker": "600000",
                "name": "600000",
                "price": 10.0,
                "turnover": 1.0,
                "market_cap": 5e10,
            },
            {
                "ticker": "600001",
                "name": "600001",
                "price": 10.0,
                "turnover": None,
                "market_cap": 5e10,
            },
            {
                "ticker": "600002",
                "name": "600002",
                "price": 10.0,
                "turnover": 0.01,
                "market_cap": 5e10,
            },
            {
                "ticker": "600003",
                "name": "600003",
                "price": 10.0,
                "turnover": 1.0,
                "market_cap": 5e8,
            },
        ]

        kept, excluded = rbq._apply_hygiene(rows)

        assert [r["ticker"] for r in kept] == ["600000"]
        assert excluded == {"suspended": 1, "low_liquidity": 1, "small_cap": 1}

    def test_missing_price_or_market_cap_is_suspended(self):
        rows = [
            {
                "ticker": "600000",
                "name": "600000",
                "price": None,
                "turnover": 1.0,
                "market_cap": 5e10,
            },
            {
                "ticker": "600001",
                "name": "600001",
                "price": 10.0,
                "turnover": 1.0,
                "market_cap": None,
            },
        ]

        kept, excluded = rbq._apply_hygiene(rows)

        assert kept == []
        assert excluded == {"suspended": 2}


class TestApplyHygieneListing:
    """3b：上市不满 1 年的次新股与已退市股排除（list_date 来自 market.stock_listing）。"""

    @staticmethod
    def _row(ticker: str) -> dict:
        return {
            "ticker": ticker,
            "name": ticker,
            "price": 10.0,
            "turnover": 1.0,
            "market_cap": 5e10,
        }

    def test_new_listing_excluded(self):
        rdate = dt.date(2026, 6, 1)
        listings = {
            "600000": (dt.date(2000, 1, 1), None),
            "600001": (dt.date(2025, 12, 1), None),  # 上市 6 个月
        }

        kept, excluded = rbq._apply_hygiene(
            [self._row("600000"), self._row("600001")], listings, rdate
        )

        assert [r["ticker"] for r in kept] == ["600000"]
        assert excluded == {"new_listing": 1}

    def test_delisted_excluded(self):
        rdate = dt.date(2026, 6, 1)
        listings = {"600001": (dt.date(2000, 1, 1), dt.date(2026, 5, 1))}

        kept, excluded = rbq._apply_hygiene([self._row("600001")], listings, rdate)

        assert kept == []
        assert excluded == {"delisted": 1}

    def test_unknown_listing_kept(self):
        kept, excluded = rbq._apply_hygiene([self._row("600001")], {}, dt.date(2026, 6, 1))

        assert len(kept) == 1
        assert excluded == {}


class TestCandidateCountWiring:
    """run_preset_backtest 把 select_portfolio 的候选数写进期结果与 yearly（门槛 5）。"""

    BUY = dt.date(2024, 5, 6)
    SELL = dt.date(2024, 8, 30)

    @staticmethod
    def _fin() -> list:
        from market.domain import FinancialMetricEntry

        return [
            FinancialMetricEntry(
                fiscal_year=2023, fiscal_period="Q4", metric_name="net_income", metric_value=2e9
            ),
            FinancialMetricEntry(
                fiscal_year=2023, fiscal_period="Q4", metric_name="eps", metric_value=1.0
            ),
        ]

    def _shared(self) -> rbq.SharedData:
        buy, sell = self.BUY, self.SELL
        bar = DayBar(close=20.0, adjusted_close=20.0, volume=1e6, outstanding_share=1e9)
        bar_hi = DayBar(close=30.0, adjusted_close=30.0, volume=1e6, outstanding_share=1e9)
        return rbq.SharedData(
            start=dt.date(2024, 1, 1),
            end=sell,
            tickers=["600000", "600001"],
            rebalance_dates=[buy],
            last_trade_date=sell,
            financials_by_period={(2023, "Q4"): {"600000": self._fin(), "600001": self._fin()}},
            industry_map={},
            industry_history={},
            listings={},
            bond_yields=[],
            bench=[{"date": buy, "close": 100.0}, {"date": sell, "close": 110.0}],
            market_by_date={
                buy: {"600000": bar, "600001": bar_hi},
                sell: {"600000": bar, "600001": bar_hi},
            },
        )

    @staticmethod
    def _preset(rule: dict):
        from types import SimpleNamespace

        return SimpleNamespace(name="测试预设", style_tag="industrial", quant_rules=[rule])

    @pytest.mark.asyncio
    async def test_candidate_count_written_to_yearly_and_meta_has_benchmark(self):
        preset = self._preset(
            {"metric": "price", "op": ">", "value": 15.0, "missing_data_policy": "exclude"}
        )
        result = await rbq.run_preset_backtest(None, preset, self._shared())
        row = result["yearly"][0]
        assert row["candidate_count"] == 2
        assert len(row["holdings"]) == 2
        assert "H00300" in result["meta"]["benchmark"]

    @pytest.mark.asyncio
    async def test_empty_period_records_zero_candidates(self):
        preset = self._preset(
            {"metric": "price", "op": ">", "value": 100.0, "missing_data_policy": "exclude"}
        )
        result = await rbq.run_preset_backtest(None, preset, self._shared())
        row = result["yearly"][0]
        assert row["empty"] is True
        assert row["candidate_count"] == 0


class TestIndustryHistory:
    """4：行业按调仓日取历史分类（申万计入日期），无历史/无名称回退当前行业。"""

    @staticmethod
    def _shared() -> rbq.SharedData:
        return rbq.SharedData(
            start=dt.date(2010, 1, 1),
            end=dt.date(2026, 12, 1),
            tickers=["600000", "000001"],
            rebalance_dates=[],
            last_trade_date=dt.date(2026, 12, 1),
            financials_by_period={},
            industry_map={"600000": "银行", "000001": "机械设备"},
            industry_history={
                "000001": [
                    (dt.date(2015, 1, 1), "电子"),
                    (dt.date(2020, 1, 1), "计算机"),
                ]
            },
            listings={},
            bond_yields=[],
            bench=[],
            market_by_date={},
        )

    def test_uses_industry_effective_at_rebalance_date(self):
        shared = self._shared()

        assert shared.industry_on(dt.date(2018, 1, 1))["000001"] == "电子"
        assert shared.industry_on(dt.date(2025, 1, 1))["000001"] == "计算机"

    def test_falls_back_to_current_industry_before_first_history(self):
        shared = self._shared()

        assert shared.industry_on(dt.date(2010, 1, 1))["000001"] == "机械设备"

    def test_keeps_current_industry_for_tickers_without_history(self):
        shared = self._shared()

        assert shared.industry_on(dt.date(2025, 1, 1))["600000"] == "银行"

    def test_null_history_name_falls_back_to_current(self):
        shared = self._shared()
        shared.industry_history = {"000001": [(dt.date(2015, 1, 1), None)]}

        assert shared.industry_on(dt.date(2018, 1, 1))["000001"] == "机械设备"


class TestCollectNeededMetrics:
    """财务加载指标过滤：派生指标换底层指标、保留回测内部依赖、剔除快照/派生名。"""

    @staticmethod
    def _preset(rules: list[dict], qualitative: list | None = None):
        from types import SimpleNamespace

        return SimpleNamespace(quant_rules=rules, qualitative=qualitative or [])

    def test_maps_derived_metrics_to_underlying_inputs(self):
        preset = self._preset(
            [
                {"metric": "cfo_to_ni", "op": ">", "value": 0.8},
                {"metric": "pe", "op": "<", "value": 25},
                {"metric": "pe_adj", "op": "<", "value": 25},
                {"metric": "pb", "op": "<", "value": 3},
                {"metric": "peg", "op": "<", "value": 2},
                {"metric": "fcf_yield", "op": ">", "value": 0},
                {"metric": "fcf_yield_ttm", "op": ">", "value": 0},
                {"metric": "roe_ttm", "op": ">", "value": 15},
                {"metric": "roic_ttm", "op": ">", "value": 10},
                {"metric": "npl_ratio", "op": "<", "value": 2},
                {"metric": "market_cap", "op": ">", "value": 1e10},
            ]
        )

        names = set(rbq.collect_needed_metrics([preset]))

        # 派生指标不落库、快照字段不在 financial_metrics → 都不应出现在过滤列表
        assert names.isdisjoint(
            {
                "cfo_to_ni",
                "pe",
                "pe_adj",
                "pb",
                "peg",
                "fcf_yield",
                "fcf_yield_ttm",
                "roe_ttm",
                "roic_ttm",
                "npl_ratio",
                "market_cap",
            }
        )
        # 派生指标依赖的底层财务指标必须命中（PB 已切 bvps，不再查资产负债项）
        assert {
            "operating_cash_flow",
            "net_income",
            "net_income_growth",
            "net_income_adj",
            "bvps",
            "eps",
            "roic",
            "fcff",
            "non_performing_loan",
            "gross_loans",
        } <= names
        assert "total_assets" not in names
        assert "total_liabilities" not in names

    def test_includes_backtest_internal_metrics_and_fact_checks(self):
        preset = self._preset(
            [{"metric": "roe", "op": ">", "value": 15}],
            qualitative=[
                {"type": "fact_check", "check": "cash_coverage", "metric": "first_adequacy_ratio"},
                {"type": "fact_check", "check": "receivable_divergence"},
                {"type": "fact_check", "check": "goodwill_ratio"},
                "定性描述字符串（非 fact_check 字典）",
            ],
        )

        names = set(rbq.collect_needed_metrics([preset]))

        assert {
            "roe",
            # 回测内部：总股本反推 / 金融类型识别
            "net_income",
            "eps",
            "gross_loans",
            "non_performing_loan",
            "earned_premium",
            "solvency_ar",
            # fact_check 依赖
            "first_adequacy_ratio",
            "accounts_receivable",
            "inventory",
            "revenue",
            "total_assets",
            "goodwill_ratio",
        } <= names


class TestTtmSlices:
    """回测 TTM：规则求值使用「当期 + 上年Q4 + 上年同期」合并财务，快照仍用当期。"""

    BUY = dt.date(2024, 9, 2)
    SELL = dt.date(2024, 12, 2)

    def test_merge_ttm_financials_combines_slices_without_mutating_current(self):
        from market.domain import FinancialMetricEntry

        def _e(year: int, period: str, metric: str, value: float):
            return FinancialMetricEntry(
                fiscal_year=year, fiscal_period=period, metric_name=metric, metric_value=value
            )

        cur = [_e(2024, "Q2", "net_income", 8e8)]
        history = {
            (2024, "Q2"): {"600000": cur, "600002": [_e(2024, "Q2", "eps", 1.0)]},
            (2023, "Q4"): {"600000": [_e(2023, "Q4", "net_income", 1e9)]},
            (2023, "Q2"): {"600000": [_e(2023, "Q2", "net_income", 4e8)]},
        }

        merged = rbq._merge_ttm_financials(history[(2024, "Q2")], history, (2024, "Q2"))

        assert len(merged["600000"]) == 3
        assert {e.fiscal_year for e in merged["600000"]} == {2023, 2024}
        # 当期原始列表不被原地追加
        assert len(cur) == 1
        # 年报期无需切片：原样返回当期财务
        assert rbq._merge_ttm_financials({"600000": cur}, history, (2024, "Q4")) == {"600000": cur}

    def test_run_preset_backtest_evaluates_roe_ttm_with_slices(self):
        from types import SimpleNamespace

        from market.domain import FinancialMetricEntry

        def _e(year: int, period: str, metric: str, value: float):
            return FinancialMetricEntry(
                fiscal_year=year, fiscal_period=period, metric_name=metric, metric_value=value
            )

        bar = DayBar(close=10.0, adjusted_close=10.0, volume=1e6, outstanding_share=1e9)
        financials_by_period = {
            (2024, "Q2"): {
                # AAA TTM ROE 14%（不通过 roe_ttm > 15）
                "600000": [
                    _e(2024, "Q2", "net_income", 8e8),
                    _e(2024, "Q2", "eps", 0.8),
                    _e(2024, "Q2", "bvps", 10.0),
                ],
                # BBB TTM ROE 20%（通过）
                "600001": [
                    _e(2024, "Q2", "net_income", 1.2e9),
                    _e(2024, "Q2", "eps", 1.2),
                    _e(2024, "Q2", "bvps", 10.0),
                ],
            },
            (2023, "Q4"): {
                "600000": [
                    _e(2023, "Q4", "net_income", 1.0e9),
                    _e(2023, "Q4", "eps", 1.0),
                    _e(2023, "Q4", "bvps", 10.0),
                ],
                "600001": [
                    _e(2023, "Q4", "net_income", 1.2e9),
                    _e(2023, "Q4", "eps", 1.2),
                    _e(2023, "Q4", "bvps", 10.0),
                ],
            },
            (2023, "Q2"): {
                "600000": [
                    _e(2023, "Q2", "net_income", 4e8),
                    _e(2023, "Q2", "eps", 0.4),
                    _e(2023, "Q2", "bvps", 10.0),
                ],
                "600001": [
                    _e(2023, "Q2", "net_income", 4e8),
                    _e(2023, "Q2", "eps", 0.4),
                    _e(2023, "Q2", "bvps", 10.0),
                ],
            },
        }
        shared = rbq.SharedData(
            start=dt.date(2024, 1, 1),
            end=self.SELL,
            tickers=["600000", "600001"],
            rebalance_dates=[self.BUY],
            last_trade_date=self.SELL,
            financials_by_period=financials_by_period,
            industry_map={},
            industry_history={},
            listings={},
            bond_yields=[],
            bench=[
                {"date": self.BUY, "close": 100.0},
                {"date": self.SELL, "close": 105.0},
            ],
            market_by_date={
                self.BUY: {"600000": bar, "600001": bar},
                self.SELL: {"600000": bar, "600001": bar},
            },
        )
        preset = SimpleNamespace(
            name="测试TTM",
            style_tag="industrial",
            quant_rules=[
                {
                    "metric": "roe_ttm",
                    "op": ">",
                    "value": 15.0,
                    "missing_data_policy": "exclude",
                }
            ],
        )

        import asyncio

        result = asyncio.run(rbq.run_preset_backtest(None, preset, shared))
        row = result["yearly"][0]
        assert row["candidate_count"] == 1
        assert [h["ticker"] for h in row["holdings"]] == ["600001"]
        assert any("TTM" in d for d in result["disclaimers"])
