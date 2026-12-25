"""报告预设标注单测 — union 模式加"命中预设"列与分组说明；v1 报告不变。"""

from __future__ import annotations

import pytest

from screener.report import build_report

pytestmark = pytest.mark.fast

RUN_V1 = {
    "id": "b1a2c3d4e5f6",
    "candidate_count": 1,
    "result_count": 1,
    "criteria_text": "ROE > 15",
}

RUN_PRESETS = {
    "id": "c2b3d4e5f6a7",
    "candidate_count": 2,
    "result_count": 1,
    "criteria_text": "预设组合（union）：核心资产 + 质量价值 GARP",
}

J = {
    "ticker": "600519",
    "name": "贵州茅台",
    "recommend": True,
    "reasons": ["ROE 高"],
    "criteria_hits": [{"criterion": "盈利具有持续性", "hit": True, "evidence": "ROE 30.2"}],
    "snapshot": {
        "price": 1500.0,
        "market_cap": 1.88e12,
        "industry": "酿酒行业",
    },
    "status": "ok",
}

J_UNION = {
    **J,
    "snapshot": {**J["snapshot"], "hits": 2, "presets": ["核心资产", "质量价值 GARP"]},
}


def test_v1_report_unchanged():
    """mode=None（v1）报告：无预设列、无预设标注。"""
    report = build_report(RUN_V1, [J], RUN_V1["criteria_text"], [])
    assert "| 代码 | 名称 | 行业 | 现价 | 总市值 |" in report
    assert "命中预设" not in report
    assert "命中：" not in report


def test_union_report_annotates_presets():
    """union 模式：推荐表加"命中预设"列，候选注明命中组合。"""
    report = build_report(RUN_PRESETS, [J_UNION], RUN_PRESETS["criteria_text"], [])
    assert "| 代码 | 名称 | 行业 | 现价 | 总市值 | 命中预设 |" in report
    assert "核心资产【neutral】 + 质量价值 GARP【failed】" in report
    assert "酿酒行业" in report


def test_union_report_single_preset():
    """命中单个预设也正常标注。"""
    j = {**J, "snapshot": {**J["snapshot"], "hits": 1, "presets": ["核心资产"]}}
    report = build_report(RUN_PRESETS, [j], RUN_PRESETS["criteria_text"], [])
    assert "核心资产" in report


def test_preset_evidence_annotated():
    """预设证据分层：报告按 grade 标注回测结论。"""
    from screener.seeds import PRESET_EVIDENCE

    j = {**J, "snapshot": {**J["snapshot"], "hits": 1, "presets": ["核心资产"]}}
    report = build_report(RUN_PRESETS, [j], RUN_PRESETS["criteria_text"], [])
    grade_note = PRESET_EVIDENCE["核心资产"]
    assert grade_note["note"] in report
    assert grade_note["grade"] in report  # verified/neutral/failed 徽标出现在报告中


def test_preset_evidence_seeds_complete():
    """每个内置预设都带 evidence 元数据，grade 合法。"""
    from screener.seeds import BUILTIN_PRESETS

    valid = {"verified", "neutral", "failed"}
    for p in BUILTIN_PRESETS:
        ev = p["evidence"]
        assert ev["grade"] in valid, p["name"]
        assert ev["note"], p["name"]


def test_preset_report_includes_per_stock_reasons():
    """预设模式也应输出个股理由，而不是只有表格。"""
    report = build_report(RUN_PRESETS, [J_UNION], RUN_PRESETS["criteria_text"], [])
    assert "### 贵州茅台（600519）" in report
    assert "- ROE 高" in report
    assert "- 命中：核心资产【neutral】 + 质量价值 GARP【failed】（2 个）" in report


def test_insufficient_judgement_counted_in_matching_stats():
    """标准吻合度统计纳入 verdict=insufficient 候选（此前只统计推荐+未推荐）。"""
    j_ins = {
        **J_UNION,
        "ticker": "000001",
        "name": "平安银行",
        "recommend": False,
        "verdict": "insufficient",
        "snapshot": {**J["snapshot"], "hits": 1, "presets": ["深度价值"]},
        "criteria_hits": [{"criterion": "现金充裕", "hit": True, "evidence": "缺现金数据"}],
    }
    report = build_report(RUN_PRESETS, [j_ins], RUN_PRESETS["criteria_text"], [])
    assert "- **现金充裕**：命中 1 只（如 平安银行 — 缺现金数据）" in report
    assert "本次判定未返回标准命中明细" not in report


V9_GRADES = {
    "核心资产": "neutral",
    "高成长": "verified",
    "深度价值": "verified",
    "质量价值 GARP": "failed",
    "周期反转": "neutral",
    "金融价值": "verified",
    "银行价值": "verified",
    "保险价值": "neutral",
}


def test_preset_evidence_v9_adjudication():
    """v9 三窗口证据重裁：grade 与 is_active 按规则联动，note 不再沿用旧 5 年口径。"""
    from screener.seeds import BUILTIN_PRESETS, PRESET_EVIDENCE

    assert set(PRESET_EVIDENCE) == set(V9_GRADES)
    by_name = {p["name"]: p for p in BUILTIN_PRESETS}
    for name, expected_grade in V9_GRADES.items():
        ev = PRESET_EVIDENCE[name]
        assert ev["grade"] == expected_grade, name
        assert "5年超额" not in ev["note"], name
        if expected_grade == "verified":
            assert "稳定跑赢基准" in ev["note"], name
        elif expected_grade == "failed":
            assert "回测失效" in ev["note"], name
        else:
            assert "中性" in ev["note"], name
        preset = by_name[name]
        assert preset.get("is_active", True) is (expected_grade != "failed"), name


def test_default_schedule_presets_v9():
    """v9 裁决：默认定时预设 financial,value，且引用的预设均为启用状态。"""
    from core.config import settings
    from screener.seeds import BUILTIN_PRESETS

    tags = {t.strip() for t in settings.SCREENER_SCHEDULE_PRESETS.split(",") if t.strip()}
    assert tags == {"financial", "value"}
    by_tag = {p["style_tag"]: p for p in BUILTIN_PRESETS}
    for tag in tags:
        assert by_tag[tag].get("is_active", True) is True, tag


def test_criterion_prefixes_normalized_and_merged():
    """`[深度价值] 现金充裕` 与 `深度价值 - 现金充裕` 应合并为同一条统计。"""
    j1 = {
        **J_UNION,
        "criteria_hits": [{"criterion": "[深度价值] 现金充裕", "hit": True, "evidence": "[1] x"}],
    }
    j2 = {
        **J_UNION,
        "ticker": "000001",
        "name": "平安银行",
        "criteria_hits": [{"criterion": "深度价值 - 现金充裕", "hit": True, "evidence": "[1] y"}],
    }
    run = {**RUN_PRESETS, "preset_names": ["深度价值", "核心资产", "质量价值 GARP"]}
    report = build_report(run, [j1, j2], RUN_PRESETS["criteria_text"], [])
    assert "- **现金充裕**：命中 2 只" in report
    assert "[深度价值] 现金充裕" not in report
    assert "深度价值 - 现金充裕" not in report
