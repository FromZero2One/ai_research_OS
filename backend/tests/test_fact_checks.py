"""事实检查确定性化单测（mock financials，零 LLM）。"""

from __future__ import annotations

import inspect

import pytest

from screener.fact_checks import apply_fact_check_verdict, run_fact_checks

pytestmark = pytest.mark.fast

CASH_CHECK = {"check": "cash_coverage", "threshold": 1.0, "metric": "cash_ratio"}


def _run(checks, financials=None, financial_type=None):
    return run_fact_checks(checks, financials or {}, financial_type=financial_type)


class TestCashCoverageExempt:
    """券商/金融股口径豁免：不适用 ≠ 数据不足。"""

    BROKER_CHECK = {
        "check": "cash_coverage",
        "metric": "first_adequacy_ratio",
        "threshold": 10.0,
        "exempt_financial_type": ["other"],
    }

    def test_exempt_result_for_broker(self):
        out = _run([self.BROKER_CHECK], {}, financial_type="other")
        assert out[0]["result"] == "exempt"
        assert out[0]["hit"] is True
        assert "不适用" in out[0]["detail"]

    def test_bank_missing_metric_data_gap(self):
        """银行不在豁免名单但缺指标 → 数据缺口（exempt，不判存疑）。"""
        out = _run([self.BROKER_CHECK], {}, financial_type="bank")
        assert out[0]["result"] == "exempt"
        assert out[0]["hit"] is True
        assert "数据缺口" in out[0]["detail"]

    def test_no_exempt_list_unchanged(self):
        """无豁免名单时缺指标 → 数据缺口（exempt，不判存疑）。"""
        out = _run([CASH_CHECK], {}, financial_type="other")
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
    def test_run_fact_checks_is_sync(self):
        """事实检查纯同步函数，不再需要事件循环/await。"""
        assert inspect.iscoroutinefunction(run_fact_checks) is False
        out = run_fact_checks([CASH_CHECK], {"cash_ratio": 2.0})
        assert out[0]["result"] == "pass"

    def test_unknown_check_not_found(self):
        out = _run([{"check": "unknown"}], financials={})
        assert out[0]["result"] == "not_found"

    def test_order_preserved(self):
        checks = [CASH_CHECK, {"check": "goodwill_ratio", "threshold": 30.0}]
        out = _run(checks, financials={"cash_ratio": 2.0})
        assert [r["check"] for r in out] == ["cash_coverage", "goodwill_ratio"]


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
            {"check": "receivable_divergence", "result": "fail"},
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
