"""事实检查确定性化单测（mock financials，零 LLM）。"""

from __future__ import annotations

import asyncio

import pytest

from screener.fact_checks import apply_fact_check_verdict, run_fact_checks

pytestmark = pytest.mark.fast

CASH_CHECK = {"check": "cash_coverage", "threshold": 1.0, "metric": "cash_ratio"}
PLEDGE_CHECK = {"check": "pledge_ratio"}


def _run(checks, financials=None, financial_type=None):
    return run_fact_checks_sync(checks, financials or {}, financial_type=financial_type)


def run_fact_checks_sync(checks, financials, financial_type=None):
    return asyncio.run(run_fact_checks(checks, financials, financial_type=financial_type))


class TestCashCoverageExempt:
    """券商/金融股口径豁免：不适用 ≠ 数据不足。"""

    BROKER_CHECK = {
        "check": "cash_coverage",
        "metric": "first_adequacy_ratio",
        "threshold": 10.0,
        "exempt_financial_type": ["other"],
    }

    def test_exempt_result_for_broker(self):
        out = run_fact_checks_sync([self.BROKER_CHECK], {}, financial_type="other")
        assert out[0]["result"] == "exempt"
        assert out[0]["hit"] is True
        assert "不适用" in out[0]["detail"]

    def test_bank_missing_metric_data_gap(self):
        """银行不在豁免名单但缺指标 → 数据缺口（exempt，不判存疑）。"""
        out = run_fact_checks_sync([self.BROKER_CHECK], {}, financial_type="bank")
        assert out[0]["result"] == "exempt"
        assert out[0]["hit"] is True
        assert "数据缺口" in out[0]["detail"]

    def test_no_exempt_list_unchanged(self):
        """无豁免名单时缺指标 → 数据缺口（exempt，不判存疑）。"""
        out = run_fact_checks_sync([CASH_CHECK], {}, financial_type="other")
        assert out[0]["result"] == "exempt"
        assert "数据缺口" in out[0]["detail"]

    def test_exempt_verdict_is_recommend(self):
        facts = [
            {"check": "cash_coverage", "result": "exempt", "criterion": "现金覆盖", "hit": True}
        ]
        out = apply_fact_check_verdict(facts)
        assert out["verdict"] == "recommend"


class TestCashCoverage:
    def test_computed_from_financials(self):
        out = _run([CASH_CHECK], financials={"cash_ratio": 1.8})
        assert out[0]["result"] == "pass"
        assert "1.8" in out[0]["detail"]

    def test_below_threshold_fails(self):
        out = _run([CASH_CHECK], financials={"cash_ratio": 0.3})
        assert out[0]["result"] == "fail"

    def test_missing_metric_data_gap(self):
        out = _run([CASH_CHECK], financials={})
        assert out[0]["result"] == "exempt"
        assert "数据缺口" in out[0]["detail"]


class TestRobustness:
    def test_unknown_check_not_found(self):
        out = _run([{"check": "unknown"}], financials={})
        assert out[0]["result"] == "not_found"

    def test_order_preserved(self):
        checks = [CASH_CHECK, PLEDGE_CHECK]
        out = _run(checks, financials={"cash_ratio": 2.0})
        assert [r["check"] for r in out] == ["cash_coverage", "pledge_ratio"]


class TestVerdictSynthesis:
    """纯三态判定：fail→reject、not_found→insufficient、全 pass→recommend（无 LLM 结论合并）。"""

    def test_fail_rejects(self):
        facts = [{"check": "cash_coverage", "result": "fail"}]
        out = apply_fact_check_verdict(facts)
        assert out["recommend"] is False
        assert out["verdict"] == "reject"
        assert out["reasons"]

    def test_not_found_insufficient(self):
        facts = [{"check": "cash_coverage", "result": "not_found"}]
        out = apply_fact_check_verdict(facts)
        assert out["verdict"] == "insufficient"
        assert out["recommend"] is False

    def test_reject_beats_insufficient(self):
        facts = [
            {"check": "cash_coverage", "result": "not_found"},
            {"check": "pledge_ratio", "result": "fail"},
        ]
        out = apply_fact_check_verdict(facts)
        assert out["verdict"] == "reject"

    def test_all_pass_recommends(self):
        facts = [{"check": "cash_coverage", "result": "pass"}]
        out = apply_fact_check_verdict(facts)
        assert out["verdict"] == "recommend"
        assert out["recommend"] is True

    def test_empty_facts_recommends(self):
        out = apply_fact_check_verdict([])
        assert out["verdict"] == "recommend"
        assert out["recommend"] is True


class TestPledgeRatio:
    """v4-T6a：质押比例检查（stock_pledge 快照数据，不在表 = 无质押 = pass）。"""

    CHECK = {"check": "pledge_ratio"}

    def _run(self, financials, financial_type=None, check=None):
        return run_fact_checks_sync(
            [check or self.CHECK],
            financials,
            financial_type=financial_type,
        )[0]

    def test_not_in_pledge_table_passes(self):
        """候选不在质押名单 → 无质押 → pass（不是 not_found）。"""
        out = self._run({})
        assert out["result"] == "pass"
        assert "无质押" in out["detail"]
        assert out["hit"] is True

    def test_low_ratio_passes(self):
        out = self._run({"pledge_ratio": 5.0})
        assert out["result"] == "pass"
        assert "5.0" in out["detail"]

    def test_mid_ratio_insufficient(self):
        """20~30% → insufficient（存疑不否定）。"""
        out = self._run({"pledge_ratio": 25.0})
        assert out["result"] == "insufficient"

    def test_high_ratio_fails(self):
        out = self._run({"pledge_ratio": 75.09})
        assert out["result"] == "fail"
        assert "75.1" in out["detail"]

    def test_custom_thresholds(self):
        check = {"check": "pledge_ratio", "threshold": 50.0, "threshold_low": 40.0}
        out = self._run({"pledge_ratio": 45.0}, check=check)
        assert out["result"] == "insufficient"

    def test_financial_type_exempt(self):
        check = {"check": "pledge_ratio", "exempt_financial_type": ["bank", "insurance"]}
        out = self._run({}, financial_type="bank", check=check)
        assert out["result"] == "exempt"

    def test_apply_verdict_rejects_on_high_pledge(self):
        verdict = apply_fact_check_verdict(
            [{"check": "pledge_ratio", "result": "fail", "criterion": "大股东质押比例"}]
        )
        assert verdict["verdict"] == "reject"

    def test_apply_verdict_insufficient_on_mid_pledge(self):
        verdict = apply_fact_check_verdict(
            [{"check": "pledge_ratio", "result": "insufficient", "criterion": "大股东质押比例"}]
        )
        assert verdict["verdict"] == "insufficient"
