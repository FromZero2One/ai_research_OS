"""红旗检查 T2 单测 — ingest 扩字段 + fact_checks 三项红旗。

造假样本验收以构造极端数值的单测为主（真实造假股报表已重述，
接口拉回的是重述后数据，红旗未必触发）；真实样本只做茅台零误报。
"""

from __future__ import annotations

from screener.ingest import parse_sy_row, parse_zcfz_row


class TestParseZcfzRowExtended:
    def test_new_detail_fields(self):
        row = {
            "资产-总资产": 100.0,
            "负债-总负债": 40.0,
            "股东权益合计": 60.0,
            "CURRENT_RATIO": 200,
            "资产-货币资金": 25.0,
            "资产-应收账款": 30.0,
            "资产-存货": 20.0,
        }
        entries = {e.metric_name: e.metric_value for e in parse_zcfz_row(row, 2026, "Q3")}
        assert entries["monetary_funds"] == 25.0
        assert entries["accounts_receivable"] == 30.0
        assert entries["inventory"] == 20.0

    def test_missing_optional_fields_skipped(self):
        row = {"资产-总资产": 100.0, "负债-总负债": 40.0, "股东权益合计": 60.0}
        names = {e.metric_name for e in parse_zcfz_row(row, 2026, "Q3")}
        assert "monetary_funds" not in names
        assert "accounts_receivable" not in names
        assert "inventory" not in names


class TestParseSyRow:
    def test_goodwill_ratio(self):
        """接口给小数（0.456 = 45.6%），×100 归一为百分比口径。"""
        row = {"股票代码": "300059", "商誉占净资产比例": 0.456, "商誉": 1.2e10}
        entries = {e.metric_name: e.metric_value for e in parse_sy_row(row, 2026, "Q3")}
        assert entries["goodwill_ratio"] == 45.6

    def test_missing_ratio_skipped(self):
        row = {"股票代码": "300059", "商誉": 1.2e10}
        assert parse_sy_row(row, 2026, "Q3") == []


class TestRedFlagChecks:
    """红旗检查（与 cash_coverage 同模式：financials dict 直算）。"""

    def _run(self, check: dict, financials: dict) -> dict:
        from screener.fact_checks import run_fact_checks

        results = run_fact_checks([check], financials)
        return results[0]

    def test_receivable_divergence_fail(self):
        """应收增速大幅跑赢营收 → fail（构造极端数值）。"""
        res = self._run(
            {"check": "receivable_divergence", "threshold": 20.0},
            {"receivable_growth": 60.0, "revenue_growth": 10.0},
        )
        assert res["result"] == "fail"
        assert res["hit"] is False

    def test_receivable_divergence_pass(self):
        res = self._run(
            {"check": "receivable_divergence", "threshold": 20.0},
            {"receivable_growth": 12.0, "revenue_growth": 10.0},
        )
        assert res["result"] == "pass"

    def test_receivable_divergence_missing_data(self):
        """缺对比指标 → 数据缺口（exempt，不判存疑）。"""
        res = self._run(
            {"check": "receivable_divergence", "threshold": 20.0},
            {"receivable_growth": 60.0},  # 缺 revenue_growth
        )
        assert res["result"] == "exempt"
        assert "数据缺口" in res["detail"]

    def test_receivable_divergence_small_base_pass(self):
        """占比护栏：应收/总资产 < 5% → 小基数增速失真，直接 pass（茅台误报修正）。"""
        res = self._run(
            {"check": "receivable_divergence", "threshold": 20.0},
            {
                "receivable_growth": 1327.8,
                "revenue_growth": 1.8,
                "accounts_receivable": 3.6e8,
                "total_assets": 3.18e11,  # 占比 0.11%
            },
        )
        assert res["result"] == "pass"
        assert "基数过小" in res["detail"]

    def test_inventory_divergence_small_base_pass(self):
        """存货占比 < 10% → 不判背离。"""
        res = self._run(
            {"check": "inventory_divergence", "threshold": 20.0},
            {
                "inventory_growth": 114.8,
                "revenue_growth": 10.4,
                "inventory": 1e7,
                "total_assets": 1e10,  # 占比 0.1%
            },
        )
        assert res["result"] == "pass"

    def test_receivable_divergence_big_base_still_fails(self):
        """占比达标 + 极端增速 → 仍 fail。"""
        res = self._run(
            {"check": "receivable_divergence", "threshold": 20.0},
            {
                "receivable_growth": 60.0,
                "revenue_growth": 10.0,
                "accounts_receivable": 3e10,
                "total_assets": 3.2e10,  # 占比 94%
            },
        )
        assert res["result"] == "fail"

    def test_receivable_divergence_ratio_floor_configurable(self):
        """应收占比护栏阈值可由 check.ratio_floor 配置（默认 5%）。"""
        fin = {
            "receivable_growth": 60.0,
            "revenue_growth": 10.0,
            "accounts_receivable": 2e9,
            "total_assets": 1e10,  # 占比 20%
        }
        default = self._run({"check": "receivable_divergence", "threshold": 20.0}, fin)
        assert default["result"] == "fail"
        custom = self._run(
            {"check": "receivable_divergence", "threshold": 20.0, "ratio_floor": 0.5}, fin
        )
        assert custom["result"] == "pass"
        assert "基数过小" in custom["detail"]

    def test_inventory_divergence_fail(self):
        res = self._run(
            {"check": "inventory_divergence", "threshold": 20.0},
            {"inventory_growth": 55.0, "revenue_growth": 5.0},
        )
        assert res["result"] == "fail"

    def test_goodwill_ratio_fail(self):
        res = self._run(
            {"check": "goodwill_ratio", "threshold": 30.0},
            {"goodwill_ratio": 45.0},
        )
        assert res["result"] == "fail"

    def test_goodwill_ratio_zero_passes(self):
        res = self._run(
            {"check": "goodwill_ratio", "threshold": 30.0},
            {"goodwill_ratio": 0.0},
        )
        assert res["result"] == "pass"

    def test_goodwill_ratio_exempt_financial_type(self):
        res = self._run(
            {"check": "goodwill_ratio", "threshold": 30.0, "exempt_financial_type": ["bank"]},
            {},
        )
        from screener.fact_checks import run_fact_checks

        results = run_fact_checks(
            [{"check": "goodwill_ratio", "threshold": 30.0, "exempt_financial_type": ["bank"]}],
            {},
            financial_type="bank",
        )
        assert results[0]["result"] == "exempt"
        assert res["result"] == "exempt"  # 无 financial_type 时同样按数据缺口豁免

    def test_goodwill_missing_data_not_found(self):
        """缺商誉指标 → 数据缺口（exempt，不判存疑）。"""
        res = self._run({"check": "goodwill_ratio", "threshold": 30.0}, {})
        assert res["result"] == "exempt"
        assert "数据缺口" in res["detail"]

    def test_apply_verdict_rejects_on_red_flag(self):
        """红旗 fail → 确定性 reject（apply_fact_check_verdict 既有逻辑复用）。"""
        from screener.fact_checks import apply_fact_check_verdict

        verdict = apply_fact_check_verdict(
            [{"check": "goodwill_ratio", "result": "fail", "criterion": "商誉/净资产"}]
        )
        assert verdict["verdict"] == "reject"
