"""WP-F 验收脚本纯函数单测（门槛 2–5 的判定逻辑）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

_MODULE_PATH = Path(__file__).resolve().parent.parent / "tools" / "verify_backtest_acceptance.py"
_spec = importlib.util.spec_from_file_location(
    "verify_backtest_acceptance_under_test", _MODULE_PATH
)
vba = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vba)


def _yearly(rebalance: str, sell: str, ret: float, cand: int, holdings: int = 1) -> dict:
    return {
        "rebalance_date": rebalance,
        "sell_date": sell,
        "period_days": 100,
        "return": ret,
        "candidate_count": cand,
        "holdings": [{"ticker": f"60000{i}", "return": 0.01} for i in range(holdings)],
    }


def _report(name: str, cagr: float, total_return: float, total_days: float, yearly: list) -> dict:
    return {
        "preset_name": name,
        "summary": {
            "cagr": cagr,
            "bench_cagr": 0.05,
            "total_return": total_return,
            "total_days": total_days,
        },
        "yearly": yearly,
    }


class TestCagrError:
    def test_matches_manual_annualization(self):
        nav = 1.5
        days = 1000.0
        cagr = nav ** (365.25 / days) - 1.0
        rep = _report("x", cagr, nav - 1.0, days, [])
        assert vba.cagr_error_pp(rep) == pytest.approx(0.0, abs=1e-9)

    def test_quarterly_annualization_is_flagged(self):
        """旧 ×4/期 口径（虚高年化）会被门槛 3 判失败。"""
        nav, days = 15.70, 6178.0
        wrong_cagr = nav ** (4.0 / 49) - 1.0
        rep = _report("x", wrong_cagr, nav - 1.0, days, [])
        assert vba.cagr_error_pp(rep) > 1.0


class TestMonthlyCandidateRatio:
    def test_ratio_between_months(self):
        # 候选数 5/9/11 月分别 12/6/15 → 倍差 15/6 = 2.5 < 3
        rep = _report(
            "x",
            0.0,
            0.0,
            0.0,
            [
                _yearly("2021-05-06", "2021-08-31", 0.01, 12),
                _yearly("2021-09-01", "2021-10-31", 0.01, 6),
                _yearly("2021-11-01", "2022-04-30", 0.01, 15),
            ],
        )
        stats = vba.monthly_candidate_stats(rep)
        assert set(stats) == {5, 9, 11}
        assert stats[5]["avg_candidates"] == 12
        assert vba.candidate_ratio(stats) == pytest.approx(15 / 6)

    def test_zero_candidates_in_a_month_fails(self):
        rep = _report(
            "x",
            0.0,
            0.0,
            0.0,
            [
                _yearly("2021-05-06", "2021-08-31", 0.01, 10),
                _yearly("2021-09-01", "2021-10-31", 0.01, 0),
            ],
        )
        assert vba.candidate_ratio(vba.monthly_candidate_stats(rep)) == float("inf")

    def test_missing_candidate_count_fails(self):
        row = _yearly("2021-05-06", "2021-08-31", 0.01, 5)
        row["candidate_count"] = None
        rep = _report("x", 0.0, 0.0, 0.0, [row])
        assert vba.candidate_ratio(vba.monthly_candidate_stats(rep)) == float("inf")


class TestBigHoldings:
    def test_flags_only_above_threshold_non_suspended(self):
        rep = {
            "preset_name": "x",
            "yearly": [
                {
                    "rebalance_date": "2011-05-06",
                    "sell_date": "2011-08-31",
                    "holdings": [
                        {"ticker": "601288", "return": 1.54, "suspended": False},
                        {"ticker": "600000", "return": -0.70, "suspended": False},
                        {"ticker": "600001", "return": 0.00, "suspended": True},
                        {"ticker": "600002", "return": 0.45, "suspended": False},
                    ],
                }
            ],
        }
        big = vba.big_holdings(rep)
        assert [b["ticker"] for b in big] == ["601288", "600000"]


class TestEvaluate:
    def test_eight_presets_same_benchmark_passes_gate2(self):
        reports = {
            "v8main": {
                f"p{i}": _report(
                    f"p{i}",
                    0.0,
                    0.0,
                    365.25,
                    [
                        _yearly("2021-05-06", "2021-08-31", 0.0, 10),
                        _yearly("2021-09-01", "2021-10-31", 0.0, 10),
                    ],
                )
                for i in range(8)
            }
        }
        res = vba.evaluate(reports)
        assert all(x["ok"] for x in res["gate2"])
        assert all(x["ok"] for x in res["gate5"])

    def test_benchmark_spread_or_missing_preset_fails_gate2(self):
        per_tag = {f"p{i}": _report(f"p{i}", 0.0, 0.0, 365.25, []) for i in range(8)}
        per_tag["p0"]["summary"]["bench_cagr"] = 0.06
        res = vba.evaluate({"v8main": per_tag})
        assert not res["gate2"][0]["ok"]
        res2 = vba.evaluate({"v8main": {k: per_tag[k] for k in list(per_tag)[:7]}})
        assert not res2["gate2"][0]["ok"]


class TestReportConsistency:
    def test_mismatched_total_return_flagged(self):
        rep = _report(
            "x",
            0.0,
            0.05,
            200.0,
            [
                _yearly("2021-05-06", "2021-08-31", 0.10, 1),
            ],
        )
        errs = vba.report_consistency_errors(rep)
        assert any("period_days" in e for e in errs)
        assert any("总收益" in e for e in errs)

    def test_consistent_report_has_no_errors(self):
        row = _yearly("2021-05-06", "2021-08-31", 0.10, 1)
        row["period_days"] = 117
        rep = _report("x", 0.0, 0.10, 117.0, [row])
        assert vba.report_consistency_errors(rep) == []
