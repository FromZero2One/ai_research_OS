"""事实检查 — 确定性财务规则（现金覆盖/红旗检查）。

事实类标准不应交给 LLM：财务数字直接计算。
缺指标按数据缺口（exempt）处理，不判存疑。
"""

from __future__ import annotations

_CHECK_LABELS = {
    "cash_coverage": "现金覆盖",
    "receivable_divergence": "应收增速背离",
    "inventory_divergence": "存货增速背离",
    "goodwill_ratio": "商誉/净资产",
    "pledge_ratio": "大股东质押比例",
}


def _not_found(check: str, detail: str) -> dict:
    return {
        "check": check,
        "result": "not_found",
        "evidence": "",
        "citation": None,
        "detail": detail,
        "criterion": _CHECK_LABELS.get(check, check),
        "hit": False,
    }


def _data_gap(check: str, detail: str) -> dict:
    """纯数字检查缺指标 → 数据缺口（exempt）。

    缺数据 ≠ 存疑：数字检查的 not_found 只可能是财务管道没覆盖到该指标，
    把管道缺口判成「insufficient 不推荐」会系统性误杀干净票。
    """
    return {
        "check": check,
        "result": "exempt",
        "evidence": "",
        "citation": None,
        "detail": f"数据缺口：{detail}（不判存疑）",
        "criterion": _CHECK_LABELS.get(check, check),
        "hit": True,
    }


def _check_cash_coverage_sync(check: dict, financials: dict, financial_type: str | None) -> dict:
    """现金覆盖：财务数字直接计算，阈值取 check.threshold（缺数据 → 数据缺口）。

    check.exempt_financial_type 命中候选 financial_type 时返回 exempt——
    指标口径不适用（如券商无一级资本充足率、金融股不适用工业现金比率），
    不算数据不足。
    """
    exempt_types = check.get("exempt_financial_type") or []
    if financial_type and financial_type in exempt_types:
        return {
            "check": "cash_coverage",
            "result": "exempt",
            "evidence": "",
            "citation": None,
            "detail": "不适用（该类型公司不适用此口径，已豁免）",
            "criterion": _CHECK_LABELS["cash_coverage"],
            # hit=True 表示「已决」（有明确结论），非「有证据」——本项 exempt 不依赖检索证据
            "hit": True,
        }
    metric = check.get("metric") or "cash_ratio"
    threshold = float(check.get("threshold") or 1.0)
    value = financials.get(metric)
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return _data_gap("cash_coverage", f"缺少指标 {metric}，无法计算")
    label = check.get("label") or "现金覆盖"
    op = ">=" if fv >= threshold else "<"
    result = "pass" if fv >= threshold else "fail"
    return {
        "check": "cash_coverage",
        "result": result,
        "evidence": "",
        "citation": None,
        "detail": f"{label} {fv:.2f} {op} 阈值 {threshold:.2f}",
        "criterion": _CHECK_LABELS["cash_coverage"],
        "hit": result == "pass",
    }


def _red_flag_ratio_check(
    check: dict,
    financials: dict,
    check_name: str,
    metric: str,
    *,
    compare_metric: str | None = None,
    financial_type: str | None = None,
    absolute_metric: str | None = None,
    ratio_floor: float = 0.05,
) -> dict:
    """红旗数值检查通用模板（与 cash_coverage 同模式：财务数字直算，缺数 → 数据缺口）。

    三类语义：
    - compare_metric 为 None：单指标阈值——value > threshold → fail（goodwill_ratio）。
    - compare_metric 给定：背离——value - financials[compare_metric] > threshold
      → fail（应收/存货增速 vs 营收增速，单位同为 %）。
      **占比护栏**：absolute_metric（原值，如应收账款）/ total_assets < ratio_floor
      → 直接 pass（小基数同比失真：茅台应收 1.1% 总资产，增速 +1328% 无意义）。
    """
    exempt_types = check.get("exempt_financial_type") or []
    if financial_type and financial_type in exempt_types:
        return {
            "check": check_name,
            "result": "exempt",
            "evidence": "",
            "citation": None,
            "detail": "不适用（该类型公司不适用此口径，已豁免）",
            "criterion": _CHECK_LABELS.get(check_name, check_name),
            "hit": True,
        }
    threshold = float(check.get("threshold") or 0.0)
    value = financials.get(metric)
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return _data_gap(check_name, f"缺少指标 {metric}，无法计算")
    if compare_metric is not None:
        # 占比护栏：绝对规模太小，增速无意义（小基数同比放大）
        if absolute_metric is not None:
            abs_val = financials.get(absolute_metric)
            total = financials.get("total_assets")
            try:
                share = float(abs_val) / float(total) if total else None
            except (TypeError, ValueError, ZeroDivisionError):
                share = None
            if share is not None and share < ratio_floor:
                return {
                    "check": check_name,
                    "result": "pass",
                    "evidence": "",
                    "citation": None,
                    "detail": (
                        f"占总资产 {share:.1%}（< {ratio_floor:.0%}），基数过小增速失真，不判背离"
                    ),
                    "criterion": _CHECK_LABELS.get(check_name, check_name),
                    "hit": True,
                }
        base = financials.get(compare_metric)
        try:
            fb = float(base)
        except (TypeError, ValueError):
            return _data_gap(check_name, f"缺少对比指标 {compare_metric}，无法计算")
        spread = fv - fb
        result = "fail" if spread > threshold else "pass"
        detail = f"增速 {fv:.1f}% vs 营收增速 {fb:.1f}%，背离 {spread:+.1f}pct" + (
            "" if result == "pass" else f"（阈值 {threshold:.0f}pct）"
        )
    else:
        spread = fv
        result = "fail" if fv > threshold else "pass"
        detail = f"{fv:.1f}%（阈值 {threshold:.0f}%）"
    return {
        "check": check_name,
        "result": result,
        "evidence": "",
        "citation": None,
        "detail": detail,
        "criterion": _CHECK_LABELS.get(check_name, check_name),
        "hit": result == "pass",
    }


def _check_receivable_divergence_sync(
    check: dict, financials: dict, financial_type: str | None
) -> dict:
    """应收增速背离：应收账款同比增速 − 营收同比增速 > 阈值 → fail。

    阈值随 check 传入（默认 20pct）；增速由 service 层从多期 entries 预计算。
    占比护栏：应收/总资产 < 5% 时不判（小基数同比失真）。
    """
    return _red_flag_ratio_check(
        check,
        financials,
        "receivable_divergence",
        "receivable_growth",
        compare_metric="revenue_growth",
        financial_type=financial_type,
        absolute_metric="accounts_receivable",
    )


def _check_inventory_divergence_sync(
    check: dict, financials: dict, financial_type: str | None
) -> dict:
    """存货增速背离：存货同比增速 − 营收同比增速 > 阈值 → fail。

    占比护栏：存货/总资产 < 10%（存货天然占比高，护栏相应放宽）。
    """
    floor = float(check.get("ratio_floor") or 0.10)
    return _red_flag_ratio_check(
        check,
        financials,
        "inventory_divergence",
        "inventory_growth",
        compare_metric="revenue_growth",
        financial_type=financial_type,
        absolute_metric="inventory",
        ratio_floor=floor,
    )


def _check_goodwill_ratio_sync(check: dict, financials: dict, financial_type: str | None) -> dict:
    """商誉/净资产：goodwill_ratio > 阈值 → fail（0 = 无商誉，干净）。"""
    return _red_flag_ratio_check(
        check, financials, "goodwill_ratio", "goodwill_ratio", financial_type=financial_type
    )


def _check_pledge_ratio_sync(
    check: dict, pledge_ratio: float | None, financial_type: str | None
) -> dict:
    """质押比例检查（v4-T6a）。

    数据源语义：market.stock_pledge 只含有质押的公司——
    - 候选不在表（ratio=None）→ pass（无质押，不是 not_found）
    - 银行/保险 → exempt（金融股股权质押口径不适用）
    - > 30% → fail（质押爆仓高危）；20~30% → insufficient（存疑）
    """
    exempt_types = check.get("exempt_financial_type") or []
    if financial_type and financial_type in exempt_types:
        return {
            "check": "pledge_ratio",
            "result": "exempt",
            "evidence": "",
            "citation": None,
            "detail": "不适用（金融股股权质押口径不适用，已豁免）",
            "criterion": _CHECK_LABELS["pledge_ratio"],
            "hit": True,
        }
    if pledge_ratio is None:
        return {
            "check": "pledge_ratio",
            "result": "pass",
            "evidence": "",
            "citation": None,
            "detail": "无质押（不在质押名单中）",
            "criterion": _CHECK_LABELS["pledge_ratio"],
            "hit": True,
        }
    threshold_high = float(check.get("threshold") or 30.0)
    threshold_low = float(check.get("threshold_low") or 20.0)
    if pledge_ratio > threshold_high:
        result = "fail"
        detail = f"质押比例 {pledge_ratio:.1f}%（> {threshold_high:.0f}%，质押爆仓高危）"
    elif pledge_ratio > threshold_low:
        result = "insufficient"
        detail = f"质押比例 {pledge_ratio:.1f}%（{threshold_low:.0f}%~{threshold_high:.0f}%，存疑）"
    else:
        result = "pass"
        detail = f"质押比例 {pledge_ratio:.1f}%（≤ {threshold_low:.0f}%，正常）"
    return {
        "check": "pledge_ratio",
        "result": result,
        "evidence": "",
        "citation": None,
        "detail": detail,
        "criterion": _CHECK_LABELS["pledge_ratio"],
        "hit": result == "pass",
    }


async def run_fact_checks(
    checks: list[dict],
    financials: dict,
    financial_type: str | None = None,
) -> list[dict]:
    """执行事实检查清单，返回顺序同输入。

    每项 {check, result: pass|fail|not_found|exempt, evidence, citation, detail}。
    exempt 含两种语义：口径豁免（金融股不适用工业口径）与数据缺口
    （数字检查缺指标，不判存疑）；detail 文本区分两者。
    附带 criterion/hit 冗余字段以兼容 criteria_hits 下游消费（报告/导出/证据守卫）。
    financial_type 用于 cash_coverage 的口径豁免（券商/金融股）。
    """
    results: list[dict] = []
    for check in checks:
        name = check.get("check")
        if name == "cash_coverage":
            results.append(_check_cash_coverage_sync(check, financials or {}, financial_type))
        elif name == "pledge_ratio":
            pledge = financials.get("pledge_ratio") if financials else None
            results.append(_check_pledge_ratio_sync(check, pledge, financial_type))
        elif name == "receivable_divergence":
            results.append(
                _check_receivable_divergence_sync(check, financials or {}, financial_type)
            )
        elif name == "inventory_divergence":
            results.append(
                _check_inventory_divergence_sync(check, financials or {}, financial_type)
            )
        elif name == "goodwill_ratio":
            results.append(_check_goodwill_ratio_sync(check, financials or {}, financial_type))
        else:
            results.append(_not_found(name or "unknown", "未知事实检查项，跳过"))
    return results


def apply_fact_check_verdict(fact_results: list[dict]) -> dict:
    """确定性三态判定（纯函数，零 LLM）：任一 fail → reject；
    否则任一 not_found 或 insufficient → insufficient（insufficient = 检查器明确判「存疑」，
    与缺数据同向）；全 pass/exempt（或无检查项）→ recommend。
    exempt = 口径不适用已豁免，视同通过，不算数据不足。
    优先级 reject > insufficient > recommend。
    """
    fails = [r for r in fact_results if r.get("result") == "fail"]
    missing = [r for r in fact_results if r.get("result") in ("not_found", "insufficient")]
    if fails:
        labels = "、".join(str(r.get("criterion") or r.get("check")) for r in fails)
        return {
            "recommend": False,
            "verdict": "reject",
            "reasons": [f"事实检查未通过：{labels}"],
        }
    if missing:
        labels = "、".join(str(r.get("criterion") or r.get("check")) for r in missing)
        return {
            "recommend": False,
            "verdict": "insufficient",
            "reasons": [f"事实检查数据不足：{labels}"],
        }
    return {"recommend": True, "verdict": "recommend", "reasons": []}
