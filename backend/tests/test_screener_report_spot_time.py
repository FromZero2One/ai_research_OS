"""报告快照时点标注 — 可复现性：记录行情快照采集时间。"""

from __future__ import annotations

import pytest

from screener.report import build_report

pytestmark = pytest.mark.fast


def _run() -> dict:
    return {"id": "r1", "candidate_count": 1, "result_count": 1}


def _judgement() -> dict:
    return {
        "ticker": "600519",
        "name": "贵州茅台",
        "recommend": True,
        "reasons": ["ok"],
        "criteria_hits": [],
        "snapshot": {"price": 1500.0, "market_cap": 1.88e12},
    }


class TestSpotTimestamp:
    def test_report_contains_spot_time_when_given(self):
        report = build_report(
            _run(),
            [_judgement()],
            "标准",
            [],
            spot_taken_at="本地快照（交易日 2026-12-15）",
        )
        assert "- 快照时间：本地快照（交易日 2026-12-15）" in report
        assert "新浪源" not in report
        assert "缓存" not in report

    def test_report_omits_spot_time_when_none(self):
        """未传快照时间（旧调用方）→ 不出现该行，向后兼容。"""
        report = build_report(_run(), [_judgement()], "标准", [])
        assert "快照时间" not in report
