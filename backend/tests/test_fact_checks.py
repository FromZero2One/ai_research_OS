"""事实检查确定性化单测（mock knowledge / financials，零 LLM）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from screener.fact_checks import apply_fact_check_verdict, run_fact_checks

pytestmark = pytest.mark.fast


class FakeKnowledge:
    """按 query 关键词返回预设片段，记录调用参数。"""

    def __init__(self, results: dict[str, list[str]] | None = None, error: bool = False):
        self.results = results or {}
        self.error = error
        self.calls: list[dict] = []

    async def search(self, query: str, **kwargs):
        self.calls.append({"query": query, **kwargs})
        if self.error:
            raise RuntimeError("qdrant down")
        for key, snippets in self.results.items():
            if key in query:
                return [SimpleNamespace(content=s) for s in snippets]
        return []


def _result(check: str) -> dict:
    return next(r for r in _RESULTS if r["check"] == check)


_RESULTS: list[dict] = []


def _run(checks, knowledge, financials=None):
    global _RESULTS
    _RESULTS = run_fact_checks_sync(checks, knowledge, "cid", financials or {})
    return _RESULTS


def run_fact_checks_sync(checks, knowledge, company_id, financials, financial_type=None):
    import asyncio

    return asyncio.run(
        run_fact_checks(checks, knowledge, company_id, financials, financial_type=financial_type)
    )


AUDIT_CHECK = {"check": "audit_opinion"}
LITIGATION_CHECK = {"check": "litigation"}
CASH_CHECK = {"check": "cash_coverage", "threshold": 1.0, "metric": "cash_ratio"}


class TestCashCoverageExempt:
    """券商/金融股口径豁免：不适用 ≠ 数据不足。"""

    BROKER_CHECK = {
        "check": "cash_coverage",
        "metric": "first_adequacy_ratio",
        "threshold": 10.0,
        "exempt_financial_type": ["other"],
    }

    def test_exempt_result_for_broker(self):
        out = run_fact_checks_sync(
            [self.BROKER_CHECK], FakeKnowledge({}), "cid", {}, financial_type="other"
        )
        assert out[0]["result"] == "exempt"
        assert out[0]["hit"] is True
        assert "不适用" in out[0]["detail"]

    def test_bank_missing_metric_data_gap(self):
        """银行不在豁免名单但缺指标 → 数据缺口（exempt，不判存疑）。"""
        out = run_fact_checks_sync(
            [self.BROKER_CHECK], FakeKnowledge({}), "cid", {}, financial_type="bank"
        )
        assert out[0]["result"] == "exempt"
        assert out[0]["hit"] is True
        assert "数据缺口" in out[0]["detail"]

    def test_no_exempt_list_unchanged(self):
        """无豁免名单时缺指标 → 数据缺口（exempt，不判存疑）。"""
        out = run_fact_checks_sync(
            [CASH_CHECK], FakeKnowledge({}), "cid", {}, financial_type="other"
        )
        assert out[0]["result"] == "exempt"
        assert "数据缺口" in out[0]["detail"]

    def test_exempt_verdict_is_recommend(self):
        facts = [
            {"check": "cash_coverage", "result": "exempt", "criterion": "现金覆盖", "hit": True}
        ]
        out = apply_fact_check_verdict(facts)
        assert out["verdict"] == "recommend"


class TestAuditOpinion:
    def test_unqualified_opinion_passes_with_citation(self):
        kb = FakeKnowledge(
            {
                "审计": [
                    "公司 2024 年度财务报表经立信会计师事务所审计，出具了标准无保留意见报告。"
                ],
            }
        )
        out = _run([AUDIT_CHECK], kb)
        assert out[0]["result"] == "pass"
        assert out[0]["citation"] == "[1]"

    def test_qualified_opinion_fails(self):
        kb = FakeKnowledge({"审计": ["会计师事务所对本公司出具了保留意见的审计报告。"]})
        out = _run([AUDIT_CHECK], kb)
        assert out[0]["result"] == "fail"

    def test_adverse_opinion_fails(self):
        """否定意见：最严重的审计结论，必须 fail（不能落成 not_found）。"""
        kb = FakeKnowledge({"审计": ["会计师事务所对本公司 2024 年度财务报表出具了否定意见。"]})
        out = _run([AUDIT_CHECK], kb)
        assert out[0]["result"] == "fail"

    def test_disclaimer_opinion_fails(self):
        """无法表示意见：审计范围受限的最严重情形，必须 fail。"""
        kb = FakeKnowledge({"审计": ["会计师事务所对本公司财务报表无法表示意见。"]})
        out = _run([AUDIT_CHECK], kb)
        assert out[0]["result"] == "fail"

    def test_going_concern_emphasis_insufficient(self):
        """无保留意见 + 强调事项段（持续经营重大不确定性）：
        是退市前 1-2 年的高频前置信号，不能当干净票 pass，也不至于 fail
        ——判 insufficient（存疑），note 标注关键词。"""
        kb = FakeKnowledge(
            {
                "审计": [
                    "我们出具了无保留意见的审计报告，并包含与持续经营相关的重大不确定性"
                    "事项段，提醒报表使用者关注。"
                ]
            }
        )
        out = _run([AUDIT_CHECK], kb)
        assert out[0]["result"] == "insufficient"
        assert "强调事项" in out[0]["detail"] or "持续经营" in out[0]["detail"]


class TestLitigation:
    def test_litigation_hit_fails(self):
        kb = FakeKnowledge({"诉讼": ["报告期内公司存在重大诉讼事项，并收到证监会行政处罚决定书。"]})
        out = _run([LITIGATION_CHECK], kb)
        assert out[0]["result"] == "fail"

    def test_zero_hits_not_found(self):
        kb = FakeKnowledge({})
        out = _run([LITIGATION_CHECK], kb)
        assert out[0]["result"] == "not_found"

    def test_negated_statement_insufficient_not_fail(self):
        """「报告期内未发生重大诉讼」这类自述否定句：不再误杀 reject，
        降级 insufficient（存疑）——「文本自述没有」≠「确认没有」，
        期后事项/问询函打脸由这个保留兜住。"""
        kb = FakeKnowledge({"诉讼": ["报告期内公司未发生重大诉讼、未受到行政处罚。"]})
        out = _run([LITIGATION_CHECK], kb)
        assert out[0]["result"] == "insufficient"

    def test_positive_hit_still_fails(self):
        """正常风险披露（无否定语）不受否定检测影响，仍然 fail。"""
        kb = FakeKnowledge({"诉讼": ["报告期内公司存在重大诉讼事项，涉案金额 1.2 亿元。"]})
        out = _run([LITIGATION_CHECK], kb)
        assert out[0]["result"] == "fail"


class TestCashCoverage:
    def test_computed_from_financials(self):
        out = _run([CASH_CHECK], FakeKnowledge({}), financials={"cash_ratio": 1.8})
        assert out[0]["result"] == "pass"
        assert "1.8" in out[0]["detail"]

    def test_below_threshold_fails(self):
        out = _run([CASH_CHECK], FakeKnowledge({}), financials={"cash_ratio": 0.3})
        assert out[0]["result"] == "fail"

    def test_missing_metric_data_gap(self):
        out = _run([CASH_CHECK], FakeKnowledge({}), financials={})
        assert out[0]["result"] == "exempt"
        assert "数据缺口" in out[0]["detail"]


class TestRobustness:
    def test_retrieval_failure_swallowed_as_not_found(self):
        out = _run([AUDIT_CHECK], FakeKnowledge(error=True))
        assert out[0]["result"] == "not_found"

    def test_order_preserved(self):
        checks = [CASH_CHECK, AUDIT_CHECK, LITIGATION_CHECK]
        out = _run(checks, FakeKnowledge({}), financials={"cash_ratio": 2.0})
        assert [r["check"] for r in out] == ["cash_coverage", "audit_opinion", "litigation"]


class TestVerdictSynthesis:
    """纯三态判定：fail→reject、not_found→insufficient、全 pass→recommend（无 LLM 结论合并）。"""

    def test_fail_rejects(self):
        facts = [{"check": "audit_opinion", "result": "fail"}]
        out = apply_fact_check_verdict(facts)
        assert out["recommend"] is False
        assert out["verdict"] == "reject"
        assert out["reasons"]

    def test_not_found_insufficient(self):
        facts = [{"check": "audit_opinion", "result": "not_found"}]
        out = apply_fact_check_verdict(facts)
        assert out["verdict"] == "insufficient"
        assert out["recommend"] is False

    def test_reject_beats_insufficient(self):
        facts = [
            {"check": "audit_opinion", "result": "not_found"},
            {"check": "litigation", "result": "fail"},
        ]
        out = apply_fact_check_verdict(facts)
        assert out["verdict"] == "reject"

    def test_all_pass_recommends(self):
        facts = [{"check": "audit_opinion", "result": "pass"}]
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
            [check or self.CHECK], FakeKnowledge({}), "cid", financials,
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
