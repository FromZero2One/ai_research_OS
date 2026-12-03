"""报告历史命中率段（outcome_rows）单测。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.fast

from screener.report import _fmt_outcome_summary, build_report

RUN = {"id": "r1", "candidate_count": 1, "result_count": 1}
JUDGEMENTS = [
    {
        "ticker": "600519",
        "name": "贵州茅台",
        "recommend": True,
        "status": "ok",
        "snapshot": {},
    }
]

OUTCOME_ROWS = [
    {"horizon": "3m", "ret": 0.10, "excess": 0.05},
    {"horizon": "3m", "ret": -0.02, "excess": -0.01},
    {"horizon": "3m", "ret": 0.04, "excess": 0.03},
    {"horizon": "6m", "ret": 0.20, "excess": 0.12},
]


class TestFmtOutcomeSummary:
    def test_empty_returns_no_lines(self):
        assert _fmt_outcome_summary([]) == []
        assert _fmt_outcome_summary(None) == []

    def test_groups_by_horizon(self):
        lines = _fmt_outcome_summary(OUTCOME_ROWS)
        text = "\n".join(lines)
        assert "历史命中率" in text
        assert "3个月" in text and "6个月" in text
        # 3m: 2/3 wins, avg excess (0.05-0.01+0.03)/3 ≈ +2.33%
        assert "2/3" in text

    def test_skips_horizon_without_data(self):
        lines = _fmt_outcome_summary([{"horizon": "1m", "ret": None, "excess": None}])
        # excess 为 None 的行不计入样本 → 整段无 1个月行 → 无段落输出
        assert lines == []


class TestBuildReportOutcomeSection:
    def test_report_includes_outcome_section(self):
        report = build_report(RUN, JUDGEMENTS, "ROE > 15", [], outcome_rows=OUTCOME_ROWS)
        assert "## 历史命中率" in report

    def test_report_without_outcomes_has_no_section(self):
        report = build_report(RUN, JUDGEMENTS, "ROE > 15", [])
        assert "历史命中率" not in report
