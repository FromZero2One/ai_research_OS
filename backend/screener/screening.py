"""确定性初筛 — 本地快照读取 + 量化规则求值 + 排名截断（纯函数可单测）。

全链路零 LLM：规则来自预设/组合纯函数，本模块确定性执行。
选股不再实时抓外网：快照统一由日更管道写入 ``market.stock_snapshot``，
本模块只读最近交易日；缺失时显式报错并指引运行行情日更。
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import DataSourceError, ValidationError
from market.domain import FinancialMetricEntry
from screener.periods import period_key
from screener.registry import compute_metric, derived_metrics, snapshot_fields

_OPS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
}

# 快照字段（可直接求值）；其余 metric 从财务指标取
SNAPSHOT_FIELDS = snapshot_fields()
_DERIVED_METRICS = derived_metrics()


async def fetch_market_spot(db: AsyncSession) -> tuple[list[dict], date]:
    """读取本地全市场快照（``market.stock_snapshot`` 最近交易日）。

    返回 ``(rows, trade_date)``；空表抛 ``DataSourceError`` 并指引先运行行情日更，
    不静默回退外网抓取。
    """
    from market.snapshot import load_latest_snapshot

    latest = await load_latest_snapshot(db)
    if latest is None:
        raise DataSourceError(
            "snapshot",
            "本地无全市场快照（market.stock_snapshot 为空），"
            "请先运行行情日更（POST /api/v1/scheduler/run/market_data_update）",
        )
    asof, rows = latest
    return rows, asof


def _metric_value(entries: list[FinancialMetricEntry], metric: str) -> float | None:
    """取该指标最新一期的值（按 fiscal_year, fiscal_period 降序）。"""
    best = max(
        (e for e in entries if e.metric_name == metric and e.metric_value is not None),
        key=lambda e: period_key(e.fiscal_year, e.fiscal_period),
        default=None,
    )
    return best.metric_value if best else None


def _rule_value(
    rule: dict,
    candidate: dict,
    fin_entries: list[FinancialMetricEntry],
    metric_cache: dict[str, float | None] | None = None,
) -> float | None:
    """取规则对应的指标值；数据缺失 → None。

    估值指标（pe/pb/ps）由快照市值 + 最新财务数据即时派生，不落库。
    metric_cache 传入时按指标名缓存该候选的求值结果（含 None），
    避免同一票同指标在多条规则/多个预设间重复扫描或重复派生。
    """
    metric = rule["metric"]
    if metric_cache is not None and metric in metric_cache:
        value = metric_cache[metric]
    else:
        if metric in SNAPSHOT_FIELDS:
            value = candidate.get(metric)
        elif metric in _DERIVED_METRICS:
            value = compute_metric(metric, candidate, fin_entries)
        else:
            value = _metric_value(fin_entries, metric)
        if metric_cache is not None:
            metric_cache[metric] = value
    if value is None:
        return None
    return float(value)


def _rule_hit(
    rule: dict,
    candidate: dict,
    fin_entries: list[FinancialMetricEntry],
    metric_cache: dict[str, float | None] | None = None,
) -> bool | None:
    """单条规则求值：True=命中，False=不命中，None=数据缺失。

    规则字段非法（value 非数值、op 不在支持集）抛 ValidationError——
    把坏规则的失败从 run 中途 500 提前到可读的校验错误。
    """
    value = _rule_value(rule, candidate, fin_entries, metric_cache)
    if value is None:
        return None
    op = rule.get("op")
    op_fn = _OPS.get(op)
    if op_fn is None:
        raise ValidationError(
            f"预设规则操作符非法: metric={rule.get('metric')!r} op={op!r}（支持: {sorted(_OPS)}）"
        )
    try:
        threshold = float(rule["value"])
    except (TypeError, ValueError) as e:
        raise ValidationError(
            f"预设规则阈值非法: metric={rule.get('metric')!r} value={rule.get('value')!r}"
        ) from e
    return op_fn(value, threshold)


def evaluate_quant_rules(
    candidates: list[dict],
    rules: list[dict],
    financials_by_ticker: dict[str, list[FinancialMetricEntry]],
    metric_cache: dict[str, dict[str, float | None]] | None = None,
) -> tuple[list[dict], list[dict]]:
    """量化规则求值。

    返回 (通过者, 因缺数据被排除者)：
    - 规则命中 False → 淘汰（直接丢弃，不进两个列表）
    - 数据缺失且 missing_data_policy=exclude → excluded（附 missing 指标列表，即使命中了其他规则）
    - 数据缺失且 missing_data_policy=include → 放行并计入命中
    通过者附 score 字段（命中数/适用规则数）。

    每候选按指标缓存求值结果（票内多条规则共享）；传入外部 metric_cache
    （{ticker: {metric: value}}）时跨调用/跨预设复用同一份预算。
    """
    passed: list[dict] = []
    excluded: list[dict] = []
    for cand in candidates:
        fin_entries = financials_by_ticker.get(cand["ticker"], [])
        if metric_cache is not None:
            cand_cache = metric_cache.setdefault(cand["ticker"], {})
        else:
            cand_cache = {}
        hits = 0
        dropped = False
        missing_metrics: list[str] = []
        for rule in rules:
            result = _rule_hit(rule, cand, fin_entries, cand_cache)
            if result is None:
                if rule.get("missing_data_policy", "exclude") == "include":
                    hits += 1  # 缺数据放行并计入命中
                else:
                    missing_metrics.append(rule["metric"])
                continue
            if result:
                hits += 1
            else:
                dropped = True
                break
        if dropped:
            continue
        if missing_metrics:
            # exclude 策略的规则缺数据 → 排除（报告会列出缺失指标）
            excluded.append({**cand, "missing": missing_metrics})
            continue
        passed.append({**cand, "score": score_candidate(hits, len(rules))})
    return passed, excluded


def score_candidate(hit: int, applicable: int) -> float:
    """初筛得分 = 命中条件数 / 适用条件数；无规则时 0.0。"""
    if applicable <= 0:
        return 0.0
    return hit / applicable


def rank_candidates(passed: list[dict], limit: int = 50) -> list[dict]:
    """按 score ↓、market_cap ↓ 排名，截断到 limit。"""
    ranked = sorted(
        passed,
        key=lambda c: (
            c.get("score", 0.0),
            c.get("market_cap") or 0.0,
        ),
        reverse=True,
    )
    return ranked[:limit]


def cap_by_industry(
    candidates: list[dict], max_per_industry: int, limit: int | None = None
) -> list[dict]:
    """行业集中度上限：按现有顺序保留，每个行业最多 N 只，再截断。"""
    if max_per_industry <= 0:
        return candidates[:limit] if limit else candidates
    counts: dict[str, int] = {}
    out: list[dict] = []
    for cand in candidates:
        industry = cand.get("industry") or "未知"
        if counts.get(industry, 0) >= max_per_industry:
            continue
        counts[industry] = counts.get(industry, 0) + 1
        out.append(cand)
        if limit and len(out) >= limit:
            break
    return out
