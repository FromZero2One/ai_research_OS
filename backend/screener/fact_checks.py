"""事实检查 — 确定性规则替代 LLM 判断（审计意见/诉讼/现金覆盖）。

事实类标准不应交给 LLM：检索命中关键词即可判定，财务数字直接计算。
检索失败一律吞掉按 not_found（保守：缺证据不等于通过）。
"""

from __future__ import annotations

import asyncio

from core.logging import logger

# 事实检查轻量检索参数：top_k=3、无并发、单次/检查
_FACT_TOP_K = 3

_CHECK_QUERIES = {
    "audit_opinion": "审计意见 审计报告 无保留意见 保留意见",
    "litigation": "诉讼 重大违规 行政处罚 立案",
}

# 诉讼/处罚命中关键词（年报里出现即视为存在风险事项）
_LITIGATION_KEYWORDS = ("重大诉讼", "行政处罚", "立案调查", "监管处罚", "违规担保")

# 否定语：关键词命中但前方紧邻否定表述时，视为公司自述无此类事项。
# 「文本自述没有」≠「确认没有」（期后事项/问询函打脸），因此降级
# insufficient 存疑，而不是静默 pass。
_NEGATION_MARKERS = ("未发生", "未存在", "不存在", "没有发生", "没有重大", "无重大")
_NEGATION_LOOKBACK = 12  # 关键词起点向前最多看的字符数

_CHECK_LABELS = {
    "audit_opinion": "审计意见",
    "litigation": "诉讼/处罚",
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
    文本检索类检查（审计/诉讼）不受此语义影响——证据缺失本来就是存疑。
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


async def _search_snippets(knowledge, query: str, company_id: str) -> list[str]:
    """单次检索（失败由调用方吞掉）。"""
    results = await knowledge.search(query, top_k=_FACT_TOP_K, company_id=company_id)
    return [getattr(r, "content", "") or str(r) for r in results if getattr(r, "content", "")]


async def _check_audit_opinion(knowledge, company_id: str) -> dict:
    """审计意见：六类三态——
    无保留（无强调事项段）→ pass；无保留 + 强调事项段/持续经营重大不确定性 →
    insufficient（退市前 1-2 年的高频前置信号，不当干净票）；保留/否定/
    无法表示意见 → fail；零命中 → not_found。
    """
    try:
        snippets = await _search_snippets(knowledge, _CHECK_QUERIES["audit_opinion"], company_id)
    except Exception as e:  # noqa: BLE001 — 检索故障不阻塞事实检查
        logger.warning("审计意见检索失败: %s", e)
        return _not_found("audit_opinion", "知识库检索失败")
    if not snippets:
        return _not_found("audit_opinion", "年报中未检索到审计意见段落")

    def _mk(result: str, detail: str, i: int, text: str, hit: bool) -> dict:
        return {
            "check": "audit_opinion",
            "result": result,
            "evidence": text[:200],
            "citation": f"[{i}]",
            "detail": detail,
            "criterion": "审计意见",
            "hit": hit,
        }

    for i, text in enumerate(snippets, 1):
        if "否定意见" in text:
            return _mk("fail", "年报被出具否定意见", i, text, False)
    for i, text in enumerate(snippets, 1):
        if "无法表示意见" in text:
            return _mk("fail", "审计机构无法表示意见", i, text, False)

    # 注意「标准无保留意见」包含子串「保留意见」——fail 判定必须先剥掉
    # 无保留类表述，否则干净票被误杀。
    def _has_qualified(t: str) -> bool:
        stripped = t.replace("标准无保留意见", "").replace("无保留意见", "")
        return "保留意见" in stripped

    for i, text in enumerate(snippets, 1):
        if _has_qualified(text):
            return _mk("fail", "年报披露保留意见", i, text, False)

    # 强调事项段 / 持续经营：比 fail 轻、比 pass 危险，判 insufficient。
    # 年报表述有变体（"与持续经营相关的重大不确定性"/"持续经营能力产生
    # 重大疑虑"等），用「持续经营」+「重大不确定性」共现判定。
    def _has_emphasis(t: str) -> bool:
        if "强调事项" in t:
            return True
        return "持续经营" in t and "重大不确定性" in t

    for i, text in enumerate(snippets, 1):
        if _has_emphasis(text):
            return _mk(
                "insufficient",
                "无保留意见但含强调事项段（持续经营重大不确定性），存疑",
                i,
                text,
                False,
            )
    for i, text in enumerate(snippets, 1):
        if "无保留意见" in text:
            return _mk("pass", "年报披露无保留意见", i, text, True)
    return _not_found("audit_opinion", "审计意见段落未含结论性表述")


def _is_negated(text: str, match_start: int) -> bool:
    """关键词命中位置前方是否有否定语。"""
    window_start = max(0, match_start - _NEGATION_LOOKBACK)
    window = text[window_start:match_start]
    return any(marker in window for marker in _NEGATION_MARKERS)


async def _check_litigation(knowledge, company_id: str) -> dict:
    """诉讼/处罚：关键词直接命中 → fail；命中但前方有否定语 →
    insufficient（公司自述无此类事项，保留存疑）；零命中 → not_found
    （缺信息不等于无风险）。"""
    try:
        snippets = await _search_snippets(knowledge, _CHECK_QUERIES["litigation"], company_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("诉讼检索失败: %s", e)
        return _not_found("litigation", "知识库检索失败")
    if not snippets:
        return _not_found("litigation", "年报中未检索到诉讼/处罚事项")
    for i, text in enumerate(snippets, 1):
        for kw in _LITIGATION_KEYWORDS:
            pos = text.find(kw)
            if pos < 0:
                continue
            if _is_negated(text, pos):
                return {
                    "check": "litigation",
                    "result": "insufficient",
                    "evidence": f"{kw}（自述否定）：{text[:150]}",
                    "citation": f"[{i}]",
                    "detail": f"年报自述未发生「{kw}」，存疑待核",
                    "criterion": "诉讼/处罚",
                    "hit": False,
                }
            return {
                "check": "litigation",
                "result": "fail",
                "evidence": f"{kw}：{text[:150]}",
                "citation": f"[{i}]",
                "detail": f"年报提及「{kw}」",
                "criterion": "诉讼/处罚",
                "hit": False,
            }
    return _not_found("litigation", "检索片段未含诉讼/处罚关键词")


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
                        f"占总资产 {share:.1%}（< {ratio_floor:.0%}），"
                        "基数过小增速失真，不判背离"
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
        detail = (
            f"增速 {fv:.1f}% vs 营收增速 {fb:.1f}%，背离 {spread:+.1f}pct"
            + ("" if result == "pass" else f"（阈值 {threshold:.0f}pct）")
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
        check, financials, "receivable_divergence", "receivable_growth",
        compare_metric="revenue_growth", financial_type=financial_type,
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
        check, financials, "inventory_divergence", "inventory_growth",
        compare_metric="revenue_growth", financial_type=financial_type,
        absolute_metric="inventory", ratio_floor=floor,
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
    knowledge,
    company_id: str | None,
    financials: dict,
    financial_type: str | None = None,
) -> list[dict]:
    """执行事实检查清单，返回顺序同输入。

    每项 {check, result: pass|fail|not_found|exempt, evidence, citation, detail}。
    exempt 含两种语义：口径豁免（金融股不适用工业口径）与数据缺口
    （数字检查缺指标，不判存疑）；detail 文本区分两者。
    附带 criterion/hit 冗余字段以兼容 criteria_hits 下游消费（报告/导出/证据守卫）。
    knowledge 或 company_id 缺失 → 全部 not_found（不做跨公司检索）。
    financial_type 用于 cash_coverage 的口径豁免（券商/金融股）。
    """
    results: list[dict] = []
    tasks: dict[int, asyncio.Task] = {}
    for idx, check in enumerate(checks):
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
        elif name in ("audit_opinion", "litigation") and knowledge is not None and company_id:
            fn = _check_audit_opinion if name == "audit_opinion" else _check_litigation
            tasks[idx] = asyncio.ensure_future(fn(knowledge, company_id))
        else:
            reason = "无知识库或公司档案，跳过检索"
            results.append(_not_found(name or "unknown", reason))

    if tasks:
        done = await asyncio.gather(*tasks.values(), return_exceptions=True)
        for (idx, _), res in zip(tasks.items(), done):
            if isinstance(res, Exception):  # noqa: BLE001
                logger.warning("事实检查异常 %s: %s", checks[idx].get("check"), res)
                res = _not_found(checks[idx].get("check") or "unknown", "检索异常")
            results.insert(idx, res)
    return results


def apply_fact_check_verdict(fact_results: list[dict]) -> dict:
    """确定性三态判定（纯函数，零 LLM）：任一 fail → reject；
    否则任一 not_found 或 insufficient → insufficient（insufficient =
    检查器明确判「存疑」：审计强调事项段、诉讼自述否定等，与缺数据同向）；
    全 pass/exempt（或无检查项）→ recommend。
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
