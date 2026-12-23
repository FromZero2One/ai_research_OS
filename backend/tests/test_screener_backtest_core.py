"""回测核心纯函数单测 — 调仓日、无未来函数、停牌处理、净值指标。"""

from __future__ import annotations

import datetime as dt
import math
import statistics

import pytest

from screener.backtest import (
    annualize,
    build_disclosure_map,
    build_period_result,
    compute_holding_returns,
    compute_nav_and_stats,
    generate_rebalance_dates,
    pick_financial_period,
    select_portfolio,
)

pytestmark = pytest.mark.fast


class TestDisclosureMap:
    def test_known_periods(self):
        m = build_disclosure_map()
        assert m[(2021, "Q1")] == dt.date(2021, 4, 30)
        assert m[(2021, "Q2")] == dt.date(2021, 8, 31)
        assert m[(2021, "Q3")] == dt.date(2021, 10, 31)
        assert m[(2021, "Q4")] == dt.date(2022, 4, 30)  # 年报次年 4-30


class TestPickFinancialPeriod:
    def test_no_lookahead_reuses_only_disclosed_period(self):
        """Review Focus 1：调仓日 2022-05-10 只能见到 2021Q4 及更早。"""
        assert pick_financial_period(dt.date(2022, 5, 10)) == (2021, "Q4")

    def test_after_august_uses_q2(self):
        """8-31 之后最近披露的是当年中报。"""
        assert pick_financial_period(dt.date(2022, 9, 15)) == (2022, "Q2")

    def test_after_october_uses_q3(self):
        assert pick_financial_period(dt.date(2022, 11, 1)) == (2022, "Q3")

    def test_before_first_disclosure_raises(self):
        """起点太早（无可披露报告期）→ raise。"""
        with pytest.raises(ValueError):
            pick_financial_period(dt.date(1995, 1, 1))


class TestGenerateRebalanceDates:
    def test_basic_series(self):
        """各披露截止日后的首个交易日，升序。"""
        # 交易日历：2021-05-06（5-1 假期后）、2021-09-01、2021-11-01、2022-05-05
        price_dates = [
            dt.date(2021, 5, 6),
            dt.date(2021, 9, 1),
            dt.date(2021, 11, 1),
            dt.date(2022, 5, 5),
        ]
        out = generate_rebalance_dates(price_dates, dt.date(2021, 1, 1), dt.date(2022, 12, 31))
        assert out == [
            dt.date(2021, 5, 6),
            dt.date(2021, 9, 1),
            dt.date(2021, 11, 1),
            dt.date(2022, 5, 5),
        ]

    def test_dedupes_same_day(self):
        """年报截止日与 Q1 截止日重合（4-30）→ 只产生一个调仓日。"""
        price_dates = [dt.date(2022, 5, 5)]
        out = generate_rebalance_dates(price_dates, dt.date(2021, 1, 1), dt.date(2022, 12, 31))
        assert out == [dt.date(2022, 5, 5)]

    def test_empty_calendar_raises(self):
        """Review Focus 3：空日历 raise，不产出退化回测。"""
        with pytest.raises(ValueError, match="无价格日历"):
            generate_rebalance_dates([], dt.date(2021, 1, 1), dt.date(2022, 12, 31))

    def test_cutoff_dates_outside_range_skipped(self):
        """截止日不在回测区间内 → 不生成对应调仓日。"""
        price_dates = [dt.date(2021, 5, 6), dt.date(2021, 9, 1)]
        out = generate_rebalance_dates(price_dates, dt.date(2021, 6, 1), dt.date(2021, 12, 31))
        assert out == [dt.date(2021, 9, 1)]  # 2021-04-30 截止日 < start(6-1)


class TestComputeHoldingReturns:
    def test_simple_return(self):
        portfolio = [{"ticker": "600519", "name": "茅台"}]
        out = compute_holding_returns(
            portfolio, buy_prices={"600519": 100.0}, sell_prices={"600519": 110.0}
        )
        assert out[0]["return"] == pytest.approx(0.10)
        assert out[0]["suspended"] is False

    def test_costs_applied_to_round_trip(self):
        portfolio = [{"ticker": "600519", "name": "茅台"}]
        out = compute_holding_returns(
            portfolio,
            buy_prices={"600519": 100.0},
            sell_prices={"600519": 110.0},
            cost_buy=0.0013,
            cost_sell=0.0018,
        )
        expected = (110.0 * (1 - 0.0018)) / (100.0 * (1 + 0.0013)) - 1.0
        assert out[0]["return"] == pytest.approx(expected)

    def test_suspended_stock_zero_return(self):
        """Review Focus 4：卖出价缺失（停牌）→ 收益 0 + suspended 标注。"""
        portfolio = [{"ticker": "600519", "name": "茅台"}]
        out = compute_holding_returns(portfolio, buy_prices={"600519": 100.0}, sell_prices={})
        assert out[0]["return"] == 0.0
        assert out[0]["suspended"] is True


def _mk_period(
    year: int,
    ret: float,
    bench: float,
    *,
    period_days: int = 91,
    rebalance: dt.date | None = None,
) -> dict:
    """构造一个调仓期。

    年化改为按实际自然日数后 `sell_date` / `period_days` 成为必填字段，
    这里由 period_days 从调仓日推得 sell_date，保证两者自洽。
    """
    buy = rebalance or dt.date(year, 5, 6)
    return {
        "year": year,
        "rebalance_date": buy.isoformat(),
        "sell_date": (buy + dt.timedelta(days=period_days)).isoformat(),
        "period_days": period_days,
        "return": ret,
        "bench": bench,
        "holdings": [],
    }


class TestNavAndStats:
    def _period(self, year: int, ret: float, bench: float, holdings: list | None = None) -> dict:
        row = _mk_period(year, ret, bench)
        row["holdings"] = holdings or []
        return row

    def test_nav_stats_exact(self):
        periods = [
            self._period(2021, 0.10, 0.05),
            self._period(2022, -0.10, -0.05),
            self._period(2023, 0.21, 0.00),
        ]
        stats = compute_nav_and_stats(periods)
        # 累计 = 1.1 × 0.9 × 1.21 - 1 = 0.1979
        assert stats["total_return"] == pytest.approx(0.1979, rel=1e-6)
        # 基准累计 = 1.05 × 0.95 × 1.0 - 1 = -0.0025
        assert stats["bench_total_return"] == pytest.approx(-0.0025, rel=1e-6)
        # 净值序列 [1, 1.1, 0.99, 1.1989]；最大回撤 = (1.1 → 0.99) = -0.1
        assert stats["max_drawdown"] == pytest.approx(-0.1, rel=1e-6)
        # 年度胜率 = 2021 超额 +5%、2022 超额 -5%、2023 超额 +21% → 2/3
        assert stats["win_rate"] == pytest.approx(2 / 3)
        assert len(stats["yearly"]) == 3

    def test_risk_adjusted_metrics(self):
        periods = [
            self._period(2021, 0.10, 0.05),
            self._period(2022, -0.10, -0.05),
            self._period(2023, 0.21, 0.00),
            self._period(2024, 0.05, 0.02),
        ]
        stats = compute_nav_and_stats(periods, risk_free_rate=0.02)
        assert stats["annual_volatility"] > 0
        assert stats["calmar"] == pytest.approx(stats["cagr"] / abs(stats["max_drawdown"]))
        assert stats["bench_cagr"] != 0
        assert stats["excess_cagr"] == pytest.approx(stats["cagr"] - stats["bench_cagr"])
        assert isinstance(stats["sharpe"], float)
        assert isinstance(stats["sortino"], float)

    def test_zero_volatility_risk_metrics(self):
        periods = [self._period(2021, 0.0, 0.0), self._period(2022, 0.0, 0.0)]
        stats = compute_nav_and_stats(periods)
        assert stats["sharpe"] == 0.0
        assert stats["sortino"] == 0.0
        assert stats["calmar"] == 0.0

    def test_split_sample_consistency(self):
        """前半/后半均跑赢基准 → consistent_excess=True，期数正确切分。"""
        periods = [
            self._period(2021, 0.10, 0.05),
            self._period(2022, 0.10, 0.05),
            self._period(2023, 0.10, 0.05),
            self._period(2024, 0.10, 0.05),
        ]
        split = compute_nav_and_stats(periods)["split_sample"]
        assert split["first_half"]["periods_count"] == 2
        assert split["second_half"]["periods_count"] == 2
        assert split["first_half"]["excess_cagr"] > 0
        assert split["second_half"]["excess_cagr"] > 0
        assert split["consistent_excess"] is True

    def test_split_sample_detects_second_half_underperformance(self):
        periods = [
            self._period(2021, 0.10, 0.0),
            self._period(2022, 0.10, 0.0),
            self._period(2023, 0.0, 0.10),
            self._period(2024, 0.0, 0.10),
        ]
        split = compute_nav_and_stats(periods)["split_sample"]
        assert split["consistent_excess"] is False

    def test_split_sample_requires_four_periods(self):
        periods = [self._period(2021, 0.1, 0.0)] * 3
        assert compute_nav_and_stats(periods)["split_sample"] is None


class TestAnnualize:
    """年化因子：按实际自然日数，不再写死 ×4（Q3）。"""

    def test_one_full_year_equals_nav_itself(self):
        assert annualize(1.25, 365.25) == pytest.approx(0.25, rel=1e-12)

    def test_half_year_doubling_compounds_to_4x_minus_1(self):
        assert annualize(2.0, 182.625) == pytest.approx(3.0, rel=1e-6)

    def test_v6main_magnitude(self):
        """v6main 实测锚点：49 期跨 16.9 年，旧 ×4 口径把 17.7% 报成 25.2%。"""
        nav, days, n = 15.70, 6178, 49
        assert annualize(nav, days) == pytest.approx(0.1768, abs=1e-3)
        assert nav ** (4.0 / n) - 1.0 == pytest.approx(0.2521, abs=1e-3)

    def test_non_positive_inputs_return_zero(self):
        assert annualize(0.0, 1000) == 0.0
        assert annualize(1.5, 0) == 0.0
        assert annualize(-1.0, 100) == 0.0


class TestAnnualizationInStats:
    def test_cagr_uses_actual_days(self):
        periods = [
            _mk_period(2021, 0.10, 0.05, period_days=120),
            _mk_period(2022, 0.10, 0.05, period_days=120),
            _mk_period(2023, 0.10, 0.05, period_days=120),
        ]
        stats = compute_nav_and_stats(periods)
        nav, days = 1.1**3, 360
        assert stats["cagr"] == pytest.approx(nav ** (365.25 / days) - 1.0, rel=1e-12)
        # 一年 3 期（约 120 天）时旧的 ×4 口径明显偏高
        assert stats["cagr"] < nav ** (4.0 / 3) - 1.0

    def test_missing_sell_date_raises(self):
        legacy = {"year": 2021, "rebalance_date": "2021-05-06", "return": 0.1, "bench": 0.0}
        with pytest.raises(ValueError, match="period_days|sell_date"):
            compute_nav_and_stats([legacy])

    def test_inconsistent_sell_date_and_period_days_raises(self):
        bad = _mk_period(2021, 0.1, 0.0)
        bad["period_days"] = 999
        with pytest.raises(ValueError, match="不一致"):
            compute_nav_and_stats([bad])

    def test_vol_annualizes_by_actual_days(self):
        rets = [0.10, -0.05, 0.20, 0.03]
        q = compute_nav_and_stats(
            [_mk_period(2021 + i, r, 0.0, period_days=91) for i, r in enumerate(rets)]
        )
        h = compute_nav_and_stats(
            [_mk_period(2021 + i, r, 0.0, period_days=182) for i, r in enumerate(rets)]
        )
        assert h["annual_volatility"] == pytest.approx(
            q["annual_volatility"] * math.sqrt(91 / 182), rel=1e-12
        )

    def test_risk_free_rate_prorated_per_period(self):
        days = [91, 182, 91, 182]
        rets = [0.05, 0.02, 0.08, 0.01]
        periods = [
            _mk_period(2021 + i, r, 0.0, period_days=d) for i, (r, d) in enumerate(zip(rets, days))
        ]
        stats = compute_nav_and_stats(periods, risk_free_rate=0.02)
        rf = [1.02 ** (d / 365.25) - 1.0 for d in days]
        excess = [r - x for r, x in zip(rets, rf)]
        stdev = statistics.pstdev(rets)
        ann = math.sqrt(365.25 / (sum(days) / len(days)))
        assert stats["sharpe"] == pytest.approx(statistics.fmean(excess) / stdev * ann, rel=1e-12)
        assert stats["annual_volatility"] == pytest.approx(stdev * ann, rel=1e-12)


class TestPeriodResultBuilder:
    """期收益的唯一出口：bench_return 必填，空仓期基准漏不掉（Q4 签名级守卫）。"""

    def test_empty_period_keeps_benchmark_and_zero_strategy_return(self):
        p = build_period_result(
            dt.date(2021, 5, 6),
            dt.date(2021, 8, 31),
            period_return=0.0,
            bench_return=0.037,
            empty=True,
        )
        assert p["empty"] is True
        assert p["return"] == 0.0
        assert p["bench"] == pytest.approx(0.037)
        assert p["period_days"] == (dt.date(2021, 8, 31) - dt.date(2021, 5, 6)).days
        assert p["sell_date"] == "2021-08-31"
        assert p["year"] == 2021

    def test_bench_return_is_required(self):
        with pytest.raises(TypeError):
            build_period_result(dt.date(2021, 5, 6), dt.date(2021, 8, 31), period_return=0.1)

    def test_sell_date_must_be_after_rebalance_date(self):
        with pytest.raises(ValueError):
            build_period_result(
                dt.date(2021, 8, 31),
                dt.date(2021, 5, 6),
                period_return=0.0,
                bench_return=0.0,
            )

    def test_candidate_count_optional_and_carried_into_yearly(self):
        """验收门槛 5：期结果默认 candidate_count=None，传入后进 yearly 供按月统计。"""
        without = build_period_result(
            dt.date(2021, 5, 6), dt.date(2021, 8, 31), period_return=0.0, bench_return=0.0
        )
        assert without["candidate_count"] is None
        with_count = build_period_result(
            dt.date(2021, 5, 6),
            dt.date(2021, 8, 31),
            period_return=0.1,
            bench_return=0.0,
            candidate_count=7,
        )
        assert with_count["candidate_count"] == 7
        stats = compute_nav_and_stats([with_count])
        assert stats["yearly"][0]["candidate_count"] == 7


class TestSelectPortfolioCandidateStats:
    """候选数统计：规则命中数（截断前），写入可选 stats 字典。"""

    RULES = [{"metric": "price", "op": ">", "value": 1.0, "missing_data_policy": "exclude"}]

    def test_stats_records_passed_before_rank_limit(self):
        rows = [{"ticker": f"60000{i}", "name": f"T{i}", "price": 10.0 + i} for i in range(5)]
        stats: dict = {}
        ranked, _ = select_portfolio(
            dt.date(2021, 5, 6), self.RULES, rows, {}, limit=2, stats=stats
        )
        assert len(ranked) == 2
        assert stats["candidate_count"] == 5

    def test_candidate_count_zero_when_no_rows_pass(self):
        rows = [{"ticker": "600000", "name": "T", "price": 10.0}]
        rules = [{"metric": "price", "op": ">", "value": 100.0, "missing_data_policy": "exclude"}]
        stats: dict = {}
        ranked, _ = select_portfolio(dt.date(2021, 5, 6), rules, rows, {}, stats=stats)
        assert ranked == []
        assert stats["candidate_count"] == 0

    def test_stats_optional_keeps_call_signature(self):
        rows = [{"ticker": "600000", "name": "T", "price": 10.0}]
        ranked, _ = select_portfolio(dt.date(2021, 5, 6), [], rows, {}, limit=20)
        assert len(ranked) == 1


class TestBenchmarkInvariantAcrossPresets:
    """同一窗口的不同预设（含空仓期）必须得到完全相同的基准指标。"""

    RETS = [0.10, -0.05, 0.20, 0.03]
    BENCH = [0.05, -0.02, 0.03, 0.01]

    def _periods(self, empty_idx: tuple[int, ...]) -> list[dict]:
        return [
            build_period_result(
                dt.date(2021 + i, 5, 6),
                dt.date(2021 + i, 8, 31),
                period_return=0.0 if i in empty_idx else self.RETS[i],
                bench_return=self.BENCH[i],
                empty=i in empty_idx,
            )
            for i in range(4)
        ]

    def test_bench_stats_identical_bit_for_bit(self):
        full = compute_nav_and_stats(self._periods(()))
        with_empty = compute_nav_and_stats(self._periods((1, 2)))
        assert full["bench_cagr"] == with_empty["bench_cagr"]
        assert full["bench_total_return"] == with_empty["bench_total_return"]
        assert full["cagr"] != with_empty["cagr"]

    def test_all_empty_periods_do_not_freeze_benchmark(self):
        only_empty = compute_nav_and_stats(self._periods((0, 1, 2, 3)))
        assert only_empty["total_return"] == pytest.approx(0.0)
        assert only_empty["bench_total_return"] == pytest.approx(1.05 * 0.98 * 1.03 * 1.01 - 1.0)
        assert only_empty["bench_cagr"] != 0.0


class TestPickFinancialPeriodTie:
    """4-30 当天「上年 Q4」与「当年 Q1」截止日重合，必须显式选年报（Q12）。"""

    def test_april_30_prefers_prior_annual_report(self):
        assert pick_financial_period(dt.date(2021, 4, 30)) == (2020, "Q4")

    def test_tie_outcome_does_not_depend_on_map_order(self):
        m = build_disclosure_map(2015, 2025)
        forward = dict(m)
        backward = dict(reversed(list(m.items())))
        assert forward[(2020, "Q4")] == backward[(2021, "Q1")] == dt.date(2021, 4, 30)
        assert pick_financial_period(dt.date(2021, 4, 30), disclosure_map=forward) == (2020, "Q4")
        assert pick_financial_period(dt.date(2021, 4, 30), disclosure_map=backward) == (2020, "Q4")

    def test_unexpected_tie_without_annual_report_raises(self):
        m = {(2020, "Q1"): dt.date(2021, 4, 30), (2020, "Q2"): dt.date(2021, 4, 30)}
        with pytest.raises(ValueError):
            pick_financial_period(dt.date(2021, 5, 1), disclosure_map=m)
