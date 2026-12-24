"""估值派生指标单测 — PE/PB/PS 纯函数 + 底层数据依赖映射。"""

from __future__ import annotations

import pytest

from market.domain import FinancialMetricEntry
from screener.valuation import (
    QUALITY_INPUTS,
    VALUATION_METRICS,
    annualization_factor,
    derive_bank_metrics,
    derive_quality,
    derive_valuation,
    required_data_metrics,
    ttm_value,
)

pytestmark = pytest.mark.fast


def _e(metric: str, value: float, period: str = "Q2", year: int = 2026):
    return FinancialMetricEntry(
        metric_name=metric, metric_value=value, fiscal_year=year, fiscal_period=period
    )


class TestAnnualization:
    def test_factors(self):
        assert annualization_factor("Q1") == 4.0
        assert annualization_factor("Q2") == 2.0
        assert annualization_factor("Q3") == 4.0 / 3.0
        assert annualization_factor("Q4") == 1.0
        assert annualization_factor("Annual") == 1.0
        assert annualization_factor(None) == 1.0


class TestDeriveValuation:
    def test_pe_pb_ps(self):
        candidate = {"market_cap": 1e10, "price": 10.0}
        financials = [
            _e("net_income", 5e8),  # 年化 1e9 → PE 10
            _e("revenue", 2e9),  # 年化 4e9 → PS 2.5
            _e("bvps", 5.0),  # PB = 10 / 5 = 2
        ]
        values = derive_valuation(candidate, financials)
        assert values["pe"] == 10.0
        assert values["pb"] == 2.0
        assert values["ps"] == 2.5

    def test_negative_earnings_pe_missing(self):
        values = derive_valuation({"market_cap": 1e10}, [_e("net_income", -1e8)])
        assert values["pe"] is None

    def test_non_positive_bvps_pb_missing(self):
        for bad in (0.0, -2.0, None):
            financials = [] if bad is None else [_e("bvps", bad)]
            values = derive_valuation({"price": 10.0}, financials)
            assert values["pb"] is None

    def test_pb_missing_without_bvps_even_with_equity_items(self):
        """PB 只看归母口径 bvps；旧的 总资产-总负债 不回退使用。"""
        values = derive_valuation(
            {"market_cap": 1e10, "price": 10.0},
            [_e("total_assets", 8e9), _e("total_liabilities", 3e9)],
        )
        assert values["pb"] is None

    def test_missing_market_cap(self):
        values = derive_valuation({}, [_e("net_income", 5e8)])
        assert values == {metric: None for metric in VALUATION_METRICS}

    def test_peg_and_fcf_yield(self):
        financials = [
            _e("net_income", 5e8, "Q2", 2026),
            _e("net_income_growth", 20.0, "Q2", 2026),
            _e("fcff", 1e9, "Q2", 2026),
        ]
        values = derive_valuation({"market_cap": 1e10}, financials)
        # PE = 1e10 / (5e8*2) = 10；PEG = 10 / 20 = 0.5
        assert values["peg"] == 0.5
        # 旧口径取最新期累计；TTM 缺历史期回退单期年化（×2）
        assert values["fcf_yield"] == 10.0
        assert values["fcf_yield_ttm"] == 20.0

    def test_fcf_yield_ttm_uses_ttm(self):
        financials = [
            _e("fcff", 1e9, "Q4", 2025),
            _e("fcff", 6e8, "Q2", 2026),
            _e("fcff", 4e8, "Q2", 2025),
        ]
        values = derive_valuation({"market_cap": 1e10}, financials)
        # TTM FCFF = 1e9 + 6e8 - 4e8 = 1.2e9 → 12%
        assert values["fcf_yield_ttm"] == 12.0

    def test_peg_missing_when_growth_non_positive(self):
        values = derive_valuation(
            {"market_cap": 1e10},
            [_e("net_income", 5e8), _e("net_income_growth", -10.0)],
        )
        assert values["peg"] is None

    def test_uses_latest_period(self):
        financials = [
            _e("net_income", 1e8, "Q1"),
            _e("net_income", 6e8, "Q2"),
        ]
        # 无历史期 → 回退 Q2 年化（×2）：1e10 / (6e8*2)
        assert derive_valuation({"market_cap": 1e10}, financials)["pe"] == 1e10 / 1.2e9

    def test_ttm_from_annual_plus_ytd_minus_prior_ytd(self):
        financials = [
            _e("net_income", 1.2e9, "Q4", 2025),
            _e("net_income", 6e8, "Q2", 2026),
            _e("net_income", 4e8, "Q2", 2025),
            _e("revenue", 4e9, "Q4", 2025),
            _e("revenue", 2.2e9, "Q2", 2026),
            _e("revenue", 1.5e9, "Q2", 2025),
            _e("bvps", 5.0, "Q2", 2026),
        ]
        values = derive_valuation({"market_cap": 1e10, "price": 10.0}, financials)
        assert values["pe"] == 1e10 / 1.4e9  # FY2025 + 2026H1 - 2025H1
        assert values["ps"] == 1e10 / 4.7e9
        assert values["pb"] == 2.0

    def test_pe_adj_gt_pe_when_adjusted_below_parent(self):
        financials = [
            _e("net_income", 1e9, "Q4", 2025),
            _e("net_income_adj", 6e8, "Q4", 2025),
        ]
        values = derive_valuation({"market_cap": 1e10}, financials)
        assert values["pe"] == 10.0
        assert values["pe_adj"] == pytest.approx(1e10 / 6e8)
        assert values["pe_adj"] > values["pe"]

    def test_pb_uses_parent_bvps_higher_than_total_equity_pb(self):
        """少数股东权益占比 40%：归母 BPS 小于总权益/股本，PB 相应上升。"""
        # 总资产 2e10 - 总负债 1e10 = 总权益 1e10；少数股东 40% → 归母 6e9
        # 股本 1e9 → 归母 bvps 6.0；不复权价 6.0 → 新 PB 1.0，旧口径(总权益) 0.6
        financials = [
            _e("total_assets", 2e10, "Q4", 2025),
            _e("total_liabilities", 1e10, "Q4", 2025),
            _e("bvps", 6.0, "Q4", 2025),
        ]
        values = derive_valuation({"price": 6.0}, financials)
        old_pb = 6.0 / ((2e10 - 1e10) / 1e9)
        assert values["pb"] == 1.0
        assert values["pb"] > old_pb

    def test_ttm_marks_strict_vs_fallback(self):
        strict, is_ttm = ttm_value(
            [
                _e("net_income", 1.2e9, "Q4", 2025),
                _e("net_income", 6e8, "Q2", 2026),
                _e("net_income", 4e8, "Q2", 2025),
            ],
            "net_income",
        )
        assert strict == 1.4e9 and is_ttm is True
        fallback, is_ttm = ttm_value([_e("net_income", 6e8, "Q2", 2026)], "net_income")
        assert fallback == 1.2e9 and is_ttm is False

    def test_ttm_keeps_zero_prev_annual_q4(self):
        """上年 Q4 为 0.0 也是有效基数，不得被 `or` 吞掉回退年化。"""
        entries = [
            _e("net_income", 0.0, "Q4", 2025),
            _e("net_income", 4e8, "Q2", 2025),
            _e("net_income", 6e8, "Q2", 2026),
        ]
        value, is_ttm = ttm_value(entries, "net_income")
        assert value == 2e8 and is_ttm is True

    def test_ttm_falls_back_to_annual_when_q4_missing(self):
        entries = [
            _e("net_income", 1.2e9, "Annual", 2025),
            _e("net_income", 4e8, "Q2", 2025),
            _e("net_income", 6e8, "Q2", 2026),
        ]
        value, is_ttm = ttm_value(entries, "net_income")
        assert value == 1.4e9 and is_ttm is True

    def test_ttm_keeps_zero_annual(self):
        entries = [
            _e("net_income", 0.0, "Annual", 2025),
            _e("net_income", 4e8, "Q2", 2025),
            _e("net_income", 6e8, "Q2", 2026),
        ]
        value, is_ttm = ttm_value(entries, "net_income")
        assert value == 2e8 and is_ttm is True


class TestDeriveBankMetrics:
    def test_npl_ratio(self):
        values = derive_bank_metrics(
            [
                _e("non_performing_loan", 2e9),
                _e("gross_loans", 1e11),
            ]
        )
        assert values["npl_ratio"] == 2.0

    def test_missing_inputs(self):
        assert derive_bank_metrics([])["npl_ratio"] is None

    def test_required_inputs(self):
        assert required_data_metrics({"npl_ratio"}) == {"non_performing_loan", "gross_loans"}


class TestDeriveQuality:
    def test_quality_ratios(self):
        financials = [
            _e("operating_cash_flow", 7e8, "Q2", 2026),
            _e("net_income", 5e8, "Q2", 2026),
            _e("revenue", 2e9, "Q2", 2026),
            _e("total_assets", 8e9, "Q2", 2026),
        ]
        q = derive_quality(financials)
        assert q["cfo_to_ni"] == 1.4
        assert q["cfo_to_revenue"] == 35.0
        assert q["accrual_ratio"] == -5.0

    def test_negative_profit_has_no_cfo_ratio(self):
        q = derive_quality(
            [
                _e("operating_cash_flow", 1e8, "Q2", 2026),
                _e("net_income", -5e7, "Q2", 2026),
                _e("total_assets", 8e9, "Q2", 2026),
            ]
        )
        assert q["cfo_to_ni"] is None
        assert q["accrual_ratio"] is not None

    def test_roe_ttm_uses_strict_ttm_not_half_year_annualized(self):
        """半年报 ROE=8%（累计）构造样本：TTM ROE=14% < 15，在 roe_ttm>15 下不判过。

        若按单期年化（8%×2=16%）会被误判通过；TTM = FY2025 + H1 − H1 上年同期。
        """
        from screener.screening import evaluate_quant_rules

        financials = [
            # 股本 = net_income / eps = 1e9
            _e("net_income", 8e8, "Q2", 2026),
            _e("eps", 0.8, "Q2", 2026),
            _e("bvps", 10.0, "Q2", 2026),
            _e("net_income", 1.0e9, "Q4", 2025),
            _e("eps", 1.0, "Q4", 2025),
            _e("bvps", 10.0, "Q4", 2025),
            _e("net_income", 4e8, "Q2", 2025),
            _e("eps", 0.4, "Q2", 2025),
            _e("bvps", 10.0, "Q2", 2025),
        ]
        q = derive_quality(financials)
        # TTM 归母净利 = 1.0e9 + 8e8 − 4e8 = 1.4e9；平均归母净资产 1e9×10 = 1e10
        assert q["roe_ttm"] == pytest.approx(14.0)

        rule = {"metric": "roe_ttm", "op": ">", "value": 15.0, "missing_data_policy": "exclude"}
        candidate = {"ticker": "AAA", "name": "AAA", "price": 10.0, "market_cap": 1e10}
        passed, _ = evaluate_quant_rules([candidate], [rule], {"AAA": financials})
        assert passed == []

    def test_roe_ttm_uses_average_parent_equity_over_begin_and_end(self):
        # 股本 1e9；期初 bvps 8、期末 12 → 平均归母净资产 1e10
        financials = [
            _e("net_income", 5e8, "Q2", 2026),
            _e("eps", 0.5, "Q2", 2026),
            _e("bvps", 12.0, "Q2", 2026),
            _e("net_income", 1.2e9, "Q4", 2025),
            _e("eps", 1.2, "Q4", 2025),
            _e("bvps", 11.0, "Q4", 2025),
            _e("net_income", 3e8, "Q2", 2025),
            _e("eps", 0.3, "Q2", 2025),
            _e("bvps", 8.0, "Q2", 2025),
        ]
        q = derive_quality(financials)
        # TTM = 1.2e9 + 5e8 − 3e8 = 1.4e9；平均 = (8+12)/2×1e9 = 1e10 → 14%
        assert q["roe_ttm"] == pytest.approx(14.0)

    def test_roe_ttm_falls_back_to_end_bvps_when_prior_missing(self):
        financials = [
            _e("net_income", 1.0e9, "Q4", 2025),
            _e("eps", 1.0, "Q4", 2025),
            _e("bvps", 10.0, "Q4", 2025),
        ]
        q = derive_quality(financials)
        assert q["roe_ttm"] == pytest.approx(10.0)

    def test_roic_ttm_bridges_cumulative_ratio(self):
        financials = [
            _e("roic", 12.0, "Q4", 2025),
            _e("roic", 9.0, "Q3", 2026),
            _e("roic", 6.0, "Q3", 2025),
        ]
        q = derive_quality(financials)
        # FY2025 + 2026Q1-3 − 2025Q1-3 = 12 + 9 − 6 = 15
        assert q["roic_ttm"] == pytest.approx(15.0)

    def test_roic_ttm_falls_back_to_annualization_without_history(self):
        q = derive_quality([_e("roic", 7.5, "Q2", 2026)])
        assert q["roic_ttm"] == pytest.approx(15.0)


class TestRequiredDataMetrics:
    def test_pe_only_loads_net_income(self):
        assert required_data_metrics({"pe", "market_cap"}) == {"market_cap", "net_income"}

    def test_pb_loads_bvps(self):
        assert required_data_metrics({"pb"}) == {"bvps"}

    def test_ps_loads_revenue(self):
        assert required_data_metrics({"ps"}) == {"revenue"}

    def test_peg_and_fcf_yield_inputs(self):
        assert required_data_metrics({"peg"}) == {"net_income", "net_income_growth"}
        assert required_data_metrics({"fcf_yield"}) == {"fcff"}
        assert required_data_metrics({"fcf_yield_ttm"}) == {"fcff"}

    def test_ttm_quality_and_adjusted_pe_inputs(self):
        assert required_data_metrics({"roe_ttm"}) == {"net_income", "bvps", "eps"}
        assert required_data_metrics({"roic_ttm"}) == {"roic"}
        assert required_data_metrics({"pe_adj"}) == {"net_income_adj"}

    def test_quality_loads_precise_inputs(self):
        assert required_data_metrics({"cfo_to_ni"}) == {"operating_cash_flow", "net_income"}
        assert required_data_metrics({"accrual_ratio"}) == {
            "operating_cash_flow",
            "net_income",
            "total_assets",
        }
        assert QUALITY_INPUTS == {
            "operating_cash_flow",
            "net_income",
            "revenue",
            "total_assets",
            "bvps",
            "eps",
            "roic",
        }

    def test_non_valuation_unchanged(self):
        assert required_data_metrics({"roe", "market_cap"}) == {"roe", "market_cap"}
