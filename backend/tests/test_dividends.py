"""T3 股东回报单测 — fhps 解析（dividend_yield / payout_ratio）。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.fast

from screener.ingest import parse_fhps_row


class TestParseFhpsRow:
    def test_moutai_like_row(self):
        """接口口径：股息率小数（0.02312=2.312%）；分红比例「10 派 X 元」。

        payout_ratio = (每10股派现/10) / 每股收益 × 100。
        """
        row = {
            "代码": "600519",
            "现金分红-现金分红比例": 280.2423,
            "现金分红-股息率": 0.02312,
            "每股收益": 68.64,
        }
        entries = {e.metric_name: e.metric_value for e in parse_fhps_row(row, 2025, "Q4")}
        assert entries["dividend_yield"] == pytest.approx(2.312)
        assert entries["payout_ratio"] == pytest.approx((280.2423 / 10) / 68.64 * 100)

    def test_no_dividend_skipped(self):
        """无现金分红（纯送转）→ 不产条目，不是 0。"""
        row = {"代码": "300001", "送转股份-转股比例": 5.0}
        assert parse_fhps_row(row, 2025, "Q4") == []

    def test_zero_eps_skips_payout(self):
        """EPS 缺/0 → payout 跳过但 yield 保留。"""
        row = {
            "代码": "600001",
            "现金分红-现金分红比例": 10.0,
            "现金分红-股息率": 0.05,
            "每股收益": None,
        }
        entries = {e.metric_name: e.metric_value for e in parse_fhps_row(row, 2025, "Q4")}
        assert entries["dividend_yield"] == 5.0
        assert "payout_ratio" not in entries
