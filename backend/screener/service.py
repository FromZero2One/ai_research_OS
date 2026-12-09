"""Screener 编排 — 触发、状态机推进、结果落库、报告落盘。

状态机：pending → screening → completed/failed（判定为确定性规则，零 LLM）。
历史行可能仍含 judging 状态，状态枚举保留仅为兼容历史查询。
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.event_service import EventLogger
from core.logging import logger
from screener import screening
from screener.industry_ranking import compute_industry_percentiles
from screener.models import RunOutcome, ScreenerJudgement, ScreenerRun
from screener.pool import filter_pool
from screener.report import build_report, report_path_for
from screener.rules_schema import hash_criteria
from screener.valuation import required_data_metrics


def _now() -> str:
    """数据库时间统一存 UTC（与前端/接口约定一致）。"""
    return datetime.now(UTC).isoformat()


def _local_now_text() -> str:
    """报告/展示用本地时间（带 +0800 偏移，避免和 UTC 混淆）。"""
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


async def _reload_financials(
    db: AsyncSession,
    metrics: set[str],
    year: int | None = None,
    period: str | None = None,
) -> dict[str, list]:
    """加载财务指标 → {ticker: [FinancialMetricEntry]}（初筛求值用）。

    metrics 为必传且非空；year/period 可选，传入时在 SQL 层进一步过滤到指定报告期。
    禁用“全量加载”旧行为：metrics 为空时直接返回空字典，绝不执行不带指标过滤的
    全表查询，避免把全市场多期财务数据全部载入内存。
    """
    if not metrics:
        return {}

    from market.domain import FinancialMetricEntry
    from market.models import FinancialMetric

    stmt = select(FinancialMetric).where(FinancialMetric.metric_name.in_(metrics))
    if year is not None:
        stmt = stmt.where(FinancialMetric.fiscal_year == year)
    if period is not None:
        stmt = stmt.where(FinancialMetric.fiscal_period == period)
    rows = (await db.execute(stmt)).scalars().all()
    financials: dict[str, list] = {}
    for m in rows:
        financials.setdefault(m.ticker, []).append(
            FinancialMetricEntry(
                fiscal_year=m.fiscal_year,
                fiscal_period=m.fiscal_period,
                metric_name=m.metric_name,
                metric_value=m.metric_value,
            )
        )
    return financials


ACTIVE_STATUSES = ("pending", "screening", "judging")

_SNAPSHOT_METRICS = frozenset({"price", "turnover", "market_cap"})
_RANKING_METRICS = frozenset(
    {"roe", "roic", "revenue_growth", "net_income_growth", "cfo_to_ni", "pe", "pb"}
)
_JUDGE_SNAPSHOT_FIELDS = (
    "price",
    "turnover",
    "market_cap",
    "score",
    "hits",
    "presets",
    "industry",
    "sector",
    "industry_percentiles",
    "industry_score",
)


def _create_knowledge(db: AsyncSession):
    """事实检查用知识库（检索失败由 fact_checks 层吞掉并按 not_found 处理）。"""
    try:
        from knowledge.service import KnowledgeService

        # 事实检查逐只检索，reranker 会显著拖慢批量任务，这里只用 hybrid RRF
        return KnowledgeService(db, use_reranker=False)
    except Exception as e:  # noqa: BLE001 — 知识库不可用不应阻断选股
        logger.warning("事实检查知识库初始化失败，按无资料处理: %s", e)
        return None


async def _attach_industries(db: AsyncSession, candidates: list[dict]) -> None:
    """给候选补上行业/金融属性（来源 market.stock_industry；缺失时为 None）。"""
    if not candidates:
        return
    from market.models import StockIndustry
    from screener.industry import sector_of

    rows = (await db.execute(select(StockIndustry.ticker, StockIndustry.industry_name))).all()
    mapping = {ticker: name for ticker, name in rows}
    for cand in candidates:
        name = mapping.get(cand["ticker"])
        cand["industry"] = name
        cand["sector"] = sector_of(name)


def _attach_financial_types(pool: list[dict], financials: dict[str, list]) -> None:
    """区分银行/保险/其它金融：SW 一级行业把保险和券商都归为“非银金融”，
    只能靠 F10 专属指标（贷款/保费）进一步细分。"""
    for cand in pool:
        if cand.get("sector") != "financial":
            cand["financial_type"] = None
            continue
        metrics = {entry.metric_name for entry in financials.get(cand["ticker"], [])}
        industry = str(cand.get("industry") or "")
        if "gross_loans" in metrics or "non_performing_loan" in metrics or "银行" in industry:
            cand["financial_type"] = "bank"
        elif "earned_premium" in metrics or "solvency_ar" in metrics or "保险" in industry:
            cand["financial_type"] = "insurance"
        else:
            cand["financial_type"] = "other"


def _auto_pass_judgement(candidate: dict, fact_results: list[dict]) -> dict:
    """确定性判定生成器（零 LLM）：初筛命中 + 事实检查三态合成。

    verdict 规则：任一 fact fail → reject；否则任一 not_found → insufficient；
    其余 → recommend。criteria_hits 存事实检查条目（含 check/result/evidence/
    citation/detail/criterion/hit 字段，report.py 按 check/result 识别）；
    量化命中明细在 snapshot。
    """
    judgement = {
        "ticker": candidate["ticker"],
        "name": candidate.get("name"),
        "recommend": True,
        "verdict": "recommend",
        "reasons": [],
        "criteria_hits": list(fact_results),
        "snapshot": {
            k: candidate.get(k) for k in _JUDGE_SNAPSHOT_FIELDS if candidate.get(k) is not None
        },
        "status": "ok",
        "error": None,
    }
    if fact_results:
        from screener.fact_checks import apply_fact_check_verdict

        judgement.update(apply_fact_check_verdict(fact_results))
    return judgement


async def _resolve_company_id(db: AsyncSession, ticker: str) -> str | None:
    """ticker → company.id（事实检查只检索本公司文档，避免跨公司证据污染）。"""
    mapping = await _resolve_company_ids(db, [ticker])
    return mapping.get(ticker)


async def _resolve_company_ids(db: AsyncSession, tickers: list[str]) -> dict[str, str]:
    """批量 ticker → company.id：候选循环外一次 IN 查询，
    替代逐只 50+ 次往返。失败按缺档案处理（None 不入 map）。"""
    if not tickers:
        return {}
    try:
        from company.models import Company

        rows = (
            await db.execute(select(Company.ticker, Company.id).where(Company.ticker.in_(tickers)))
        ).all()
        return {t: str(cid) for t, cid in rows}
    except Exception as e:  # noqa: BLE001 — 解析失败按无档案处理
        logger.warning("批量解析公司档案失败: %s", e)
        return {}


def _latest_financials(entries: list) -> dict[str, float]:
    """最新报告期的财务指标 → {metric: value}（现金覆盖等确定性检查用）。"""
    best: dict[str, tuple] = {}
    for e in entries:
        if e.metric_value is None:
            continue
        key = (e.fiscal_year, e.fiscal_period)
        if e.metric_name not in best or key > best[e.metric_name][0]:
            best[e.metric_name] = (key, e.metric_value)
    return {k: v[1] for k, v in best.items()}


_GROWTH_BASE_METRICS = frozenset({"accounts_receivable", "inventory", "revenue"})
_TTM_INPUT_METRICS = frozenset({"net_income", "revenue", "operating_cash_flow"})
_PERIOD_DATE = {"Q1": "0331", "Q2": "0630", "Q3": "0930", "Q4": "1231", "Annual": "1231"}


async def _growth_inputs(
    db: AsyncSession,
    tickers: list[str],
    year: int,
    period: str,
) -> dict[str, dict[str, float]]:
    """候选股红旗增速输入：应收/存货同比增速（%，本期 vs 去年同期）。

    只查候选（10-30 只）× 3 指标 × 2 期，SQL 面很小。
    缺去年同期 → 该 ticker 无增速条目（检查按缺数 not_found 处理）。
    """
    if not tickers:
        return {}
    from market.models import FinancialMetric

    stmt = select(
        FinancialMetric.ticker,
        FinancialMetric.fiscal_year,
        FinancialMetric.metric_name,
        FinancialMetric.metric_value,
    ).where(
        FinancialMetric.ticker.in_(tickers),
        FinancialMetric.metric_name.in_(_GROWTH_BASE_METRICS),
        FinancialMetric.fiscal_year.in_((year, year - 1)),
        FinancialMetric.fiscal_period == period,
    )
    by_ticker_year: dict[tuple[str, int], dict[str, float]] = {}
    for ticker, fy, metric, value in (await db.execute(stmt)).all():
        if value is None:
            continue
        by_ticker_year.setdefault((ticker, fy), {})[metric] = float(value)

    out: dict[str, dict[str, float]] = {}
    for (ticker, fy), vals in by_ticker_year.items():
        prev = by_ticker_year.get((ticker, fy - 1))
        if not prev:
            continue
        growth: dict[str, float] = {}
        for metric in ("accounts_receivable", "inventory"):
            cur_v = vals.get(metric)
            prev_v = prev.get(metric)
            if cur_v is not None and prev_v not in (None, 0):
                name = (
                    "receivable_growth"
                    if metric == "accounts_receivable"
                    else "inventory_growth"
                )
                growth[name] = (cur_v / prev_v - 1.0) * 100
        cur_rev, prev_rev = vals.get("revenue"), prev.get("revenue")
        if cur_rev is not None and prev_rev not in (None, 0):
            growth["revenue_growth"] = (cur_rev / prev_rev - 1.0) * 100
        if growth:
            out[ticker] = growth
    return out


def metrics_without_any_data(needed: set[str], financials: dict[str, list]) -> list[str]:
    """needed 中在已加载财务数据里完全没有出现的指标（快照字段除外）。

    用于替代「指标无数据 → 全员 excluded → 静默 0 候选」：只要某个所需指标
    在全市场最新报告期一条数据都没有，就直接让 run 失败并报出指标名。
    """
    present = {entry.metric_name for entries in financials.values() for entry in entries}
    return sorted(m for m in needed if m not in _SNAPSHOT_METRICS and m not in present)


_YJBB_METRICS = frozenset({"roe", "gross_margin", "net_margin", "revenue", "net_income"})
_MAIN_FINANCE_METRICS = frozenset(
    {
        "eps",
        "current_ratio",
        "quick_ratio",
        "asset_turnover",
        "inventory_turnover",
        "receivables_turnover",
        "revenue_growth",
        "net_income_growth",
        "roic",
        "interest_coverage",
        "cash_ratio",
        "fcff",
        "cfo_to_operating_profit",
        "tax_rate",
        "interest_debt_ratio",
        "net_interest_margin",
        "non_performing_loan",
        "gross_loans",
        "loan_provision_ratio",
        "first_adequacy_ratio",
        "net_roi",
        "earned_premium",
        "solvency_ar",
    }
)
_BS_CF_METRICS = frozenset(
    {
        "total_assets",
        "total_liabilities",
        "debt_to_equity",
        "operating_cash_flow",
    }
)
_MONTH_TO_PERIOD = {3: "Q1", 6: "Q2", 9: "Q3", 12: "Q4"}
_PERIOD_RANK = {"Q1": 1, "Q2": 2, "Semi": 2, "Q3": 3, "Q4": 4, "Annual": 4}
_PERIOD_END = {
    "Q1": "03-31",
    "Q2": "06-30",
    "Semi": "06-30",
    "Q3": "09-30",
    "Q4": "12-31",
    "Annual": "12-31",
}


def _latest_fiscal() -> tuple[str, int, str]:
    """最近已披露报告期 (YYYYMMDD, year, Qn)。"""
    from screener.ingest import _latest_report_date

    date = _latest_report_date()
    return date, int(date[:4]), _MONTH_TO_PERIOD[int(date[4:6])]


async def _ensure_history_data(db: AsyncSession, year: int, period: str) -> bool:
    """TTM/背离地基：补拉历史报告期（上年同期 + 上年年报）的市场级财务。

    实时链路只灌最新期时，ttm_value 缺「上年年报 + 上年同期」会回退单期年化
    （季节性行业 PE 噪声大），背离检查缺同期基数会误报 not_found。回测链路的
    ensure_financial_periods 已有按期补拉，这里让实时链路对齐同一能力。
    只拉 yjbb（净利/营收）与 bs/cf（经营现金流 + 应收/存货明细），F10 不参与 TTM。
    """

    async def _try(label: str, loader, date_str: str) -> bool:
        try:
            await db.flush()
            async with db.begin_nested():
                await loader(db, date_str)
            return True
        except Exception as e:  # noqa: BLE001 — 历史期补拉失败降级为缺数据
            logger.warning("%s 历史期 %s 补拉失败: %s", label, date_str, e)
            return False

    needed = _TTM_INPUT_METRICS | _GROWTH_BASE_METRICS | {"total_assets"}
    missing = await _missing_metric_keys(db, needed, year, period)
    if not missing:
        return False
    date_str = f"{year}{_PERIOD_DATE.get(period, '1231')}"
    changed = False
    if missing & _YJBB_METRICS:
        from screener.ingest import ingest_marketwide_yjbb

        changed |= await _try("yjbb", ingest_marketwide_yjbb, date_str)
    if missing & _BS_CF_METRICS:
        from screener.ingest import ingest_marketwide_bs_cf

        changed |= await _try("bs/cf", ingest_marketwide_bs_cf, date_str)
    return changed


async def _missing_metric_keys(
    db: AsyncSession, needed: set[str], year: int, period: str
) -> set[str]:
    """needed 中在指定报告期尚无数据的指标键。"""
    from market.models import FinancialMetric

    needed = set(needed) & (_YJBB_METRICS | _MAIN_FINANCE_METRICS | _BS_CF_METRICS)
    if not needed:
        return set()
    present = set(
        (
            await db.execute(
                select(FinancialMetric.metric_name)
                .where(
                    FinancialMetric.metric_name.in_(needed),
                    FinancialMetric.fiscal_year == year,
                    FinancialMetric.fiscal_period == period,
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    return needed - present


async def _ensure_market_data(db: AsyncSession, needed: set[str]) -> bool:
    """按需补齐最新报告期的财务指标；返回是否发生入库（调用方需重新 reload）。

    缺数据会让量化规则直接排除候选，因此必须在初筛前补齐，而不是等
    `passed` 为空后再补。三类数据源互相隔离，单个失败只记录、不中断整次运行。
    """
    date, year, period = _latest_fiscal()
    changed = False

    async def _try(loader, label: str) -> bool:
        try:
            await db.flush()
            # SAVEPOINT 隔离：补采失败只回滚本次采集，不污染 run 所在事务
            async with db.begin_nested():
                await loader()
            return True
        except Exception as e:  # noqa: BLE001 — 数据源故障降级为“缺数据”
            logger.warning("%s 补采失败: %s", label, e)
            return False

    missing = await _missing_metric_keys(db, needed, year, period)
    if missing & _YJBB_METRICS:
        from screener.ingest import ingest_marketwide_yjbb

        changed |= await _try(lambda: ingest_marketwide_yjbb(db, date), "yjbb")

    missing = await _missing_metric_keys(db, needed, year, period)
    if missing & _MAIN_FINANCE_METRICS:
        from screener.ingest import ingest_marketwide_main_finance

        changed |= await _try(lambda: ingest_marketwide_main_finance(db, date), "F10 主要指标")

    missing = await _missing_metric_keys(db, needed, year, period)
    if missing & _BS_CF_METRICS:
        from screener.ingest import ingest_marketwide_bs_cf

        changed |= await _try(lambda: ingest_marketwide_bs_cf(db, date), "资产负债表/现金流")

    # TTM/背离地基：补齐上年同期 + 上年年报两个历史期；缺历史期时派生 PE/质量
    # 指标回退单期年化（季节性噪声），背离检查会因缺同期基数误判 not_found。
    for hy, hp in dict.fromkeys(((year - 1, period), (year - 1, "Q4"))):
        changed |= await _ensure_history_data(db, hy, hp)

    return changed


def _financial_asof(financials: dict[str, list]) -> str | None:
    """财务数据最新报告期（用于报告标注）。"""
    periods = {(e.fiscal_year, e.fiscal_period) for entries in financials.values() for e in entries}
    if not periods:
        return None
    year, period = max(periods, key=lambda p: (p[0], _PERIOD_RANK.get(p[1], 0)))
    end = _PERIOD_END.get(period)
    return f"{year}{period}（{year}-{end}）" if end else f"{year}{period}"


async def trigger_run(db: AsyncSession, params: dict, enqueue: bool = True) -> ScreenerRun | None:
    """手动触发一次筛选。已有 pending/running 时返回 None（路由转 409）。

    params 形如 {"mode": "presets", "pool": "all", "preset_ids": [...], "combine": "union"}，
    必填且 mode 必须为 "presets"（freeform 已删除；非法参数 ValueError → 路由层 422）。
    preset_ids 引用不存在的预设 → ValueError（路由层转 422）。
    """
    active = (
        await db.execute(
            select(ScreenerRun).where(ScreenerRun.status.in_(ACTIVE_STATUSES)).limit(1)
        )
    ).scalar_one_or_none()
    if active:
        return None

    from screener.models import CriteriaPreset

    mode = params.get("mode", "presets")
    preset_ids = params.get("preset_ids") or []
    combine = params.get("combine", "union")
    pool = params.get("pool", "all")
    if mode != "presets":
        raise ValueError(f"未知触发模式: {mode!r}")
    if combine not in {"union", "intersection", "flatten"}:
        raise ValueError(f"未知组合方式: {combine!r}")
    if not preset_ids:
        raise ValueError("presets 模式必须选择至少一个预设")
    # 去重保持顺序；非法 UUID 字符串在此转 422 而非 DB DataError 500
    preset_ids = list(dict.fromkeys(preset_ids))
    try:
        parsed_ids = [uuid.UUID(str(i)) for i in preset_ids]
    except (ValueError, AttributeError) as e:
        raise ValueError(f"preset_ids 含非法 UUID: {preset_ids}") from e
    rows = (
        (await db.execute(select(CriteriaPreset).where(CriteriaPreset.id.in_(parsed_ids))))
        .scalars()
        .all()
    )
    # 价值观纪律（v4-T5）：已禁用（回测证伪）的预设服务端拦截——
    # 前端灰态只是展示层，不依赖前端自觉。
    disabled = {str(r.id): r.name for r in rows if not r.is_active}
    if disabled:
        raise ValueError(f"预设已禁用（回测证伪）: {sorted(disabled.values())}")
    found = {str(r.id) for r in rows}
    missing = [str(i) for i in preset_ids if str(i) not in found]
    if missing:
        raise ValueError(f"预设不存在: {missing}")

    # 保持用户选择顺序；深判无定性条目时会回退用 criteria_text，
    # 因此把预设描述一并带上，避免退化成「预设组合（核心资产）」这类空泛标签。
    by_id = {str(r.id): r for r in rows}
    ordered = [by_id[str(i)] for i in parsed_ids if str(i) in by_id]
    names = " + ".join(r.name for r in ordered)
    criteria_text = f"预设组合（{combine}）：{names}"
    descriptions = "；".join(f"{r.name}：{r.description}" for r in ordered if r.description)
    if descriptions:
        criteria_text += f"\n投资逻辑：{descriptions}"

    # criteria_hash = 组装规则（compose 输出）的稳定序列化哈希 —— 同一组预设
    # 任意两次触发哈希一致，历史运行匹配据此确认同口径基线。
    from screener.compose import compose_rules

    preview = compose_rules(ordered, pool, combine)
    run = ScreenerRun(
        criteria_hash=hash_criteria(json.dumps(preview, sort_keys=True)),
        criteria_text=criteria_text,
        mode="presets",
        preset_ids=[str(i) for i in parsed_ids],
        combine_mode=combine,
        pool_override=pool,
    )
    db.add(run)
    await db.flush()


    await EventLogger(db).record(
        source="screener",
        event_type="screener.triggered",
        entity_type="screener_run",
        entity_id=str(run.id),
        summary=f"触发智能选股（hash={run.criteria_hash}）",
    )
    # 立即提交：POST 返回后前端会马上按 id 轮询，未提交会 404；
    # 同时保证 worker 拾取任务时 run 行已可见。
    await db.commit()
    # 后台直跑（task_manager 退役）：spawn 协程自开 session，POST 返回后前端按 id 轮询。
    # 必须在 commit 之后 spawn——后台任务用新 session 查 run 行，先 spawn 会
    # 在提交前查询导致 NoResultFound 竞态（2026-12-04 实测复现）。
    if enqueue:
        from core import background

        background.spawn_bg(run_screener_by_id(str(run.id)))
    return run


async def run_screener(db: AsyncSession, run_id: uuid.UUID) -> ScreenerRun:
    """执行一次筛选全流程（4 步流水线）。任何异常 → run 置 failed 后原样抛出。"""
    run = (await db.execute(select(ScreenerRun).where(ScreenerRun.id == run_id))).scalar_one()
    run.status = "screening"
    run.started_at = _now()
    await db.flush()
    # 中间状态独立提交：后台任务与 API 是不同 session，不提交的话
    # 前端在整个运行期间只能看到 pending（screening 永远不可见）。
    await db.commit()

    try:
        # ① 标准来源：presets 纯函数组装（零 LLM）
        from screener.compose import compose_rules
        from screener.models import CriteriaPreset

        rows = (
            (await db.execute(select(CriteriaPreset).where(CriteriaPreset.id.in_(run.preset_ids))))
            .scalars()
            .all()
        )
        by_id = {str(p.id): p for p in rows}
        missing = [i for i in run.preset_ids if i not in by_id]
        if missing:
            raise ValueError(f"预设已不存在（触发后被删除）: {missing}")
        presets = [by_id[i] for i in run.preset_ids]
        rules = compose_rules(presets, run.pool_override or "all", run.combine_mode or "union")
        rules["preset_ids"] = run.preset_ids
        run.rules = rules
        await db.flush()

        # ② 确定性初筛：全市场快照 → 股票池过滤 → 量化规则 → 排名截断
        spot = await screening.fetch_market_spot()
        spot_taken_at = _local_now_text()
        from company.models import Company

        watched = set(
            (await db.execute(select(Company.ticker).where(Company.is_active.is_(True))))
            .scalars()
            .all()
        )
        pool_stats: dict[str, int] = {}
        pool = filter_pool(
            spot,
            rules.get("stock_pool", {"type": "all"}),
            watched,
            excluded_out=pool_stats,
        )
        await _attach_industries(db, pool)

        # 先补齐所需财务指标，再做确定性初筛：缺数据会让规则直接排除候选，
        # 因此不能等 passed 为空后再补采。
        if run.mode == "presets":
            needed_metrics = {r["metric"] for p in presets for r in p.quant_rules}
        else:
            needed_metrics = {r["metric"] for r in rules.get("quant_rules", [])}
        # pe/pb/ps 是派生指标：补采/预检/加载都要换成底层财务指标。
        # 额外加载行业排名指标（roe/成长/现金流/估值），但不因它们缺失而阻断 run。
        # 事实检查所需的指标（如 cash_coverage 的 cash_ratio）也一并加载。
        fact_checks = rules.get("fact_checks", [])
        fact_metrics = {
            (fc.get("metric") or "cash_ratio")
            for fc in fact_checks
            if fc.get("check") == "cash_coverage"
        }
        # 红旗检查所需底层指标（增速自算要两期底数；商誉直读 goodwill_ratio）
        if any(
            fc.get("check") in ("receivable_divergence", "inventory_divergence")
            for fc in fact_checks
        ):
            fact_metrics |= {"accounts_receivable", "inventory", "revenue", "total_assets"}
        if any(fc.get("check") == "goodwill_ratio" for fc in fact_checks):
            fact_metrics.add("goodwill_ratio")
        check_metrics = required_data_metrics(needed_metrics)
        load_metrics = required_data_metrics(needed_metrics | _RANKING_METRICS) | fact_metrics
        await _ensure_market_data(db, load_metrics)
        # 按「所需指标 × 最新报告期」过滤加载（全市场多期数据全量加载不可持续）
        _date, _year, _period = _latest_fiscal()
        financials = await _reload_financials(db, metrics=load_metrics, year=_year, period=_period)
        # TTM 地基：并入上年同期/年报两期，让 ttm_value 能算严格 TTM
        #（否则派生 PE/质量指标回退单期年化，季节性行业噪声大）。
        ttm_metrics = load_metrics & _TTM_INPUT_METRICS
        if ttm_metrics:
            for hy, hp in dict.fromkeys(((_year - 1, _period), (_year - 1, "Q4"))):
                hist = await _reload_financials(db, metrics=ttm_metrics, year=hy, period=hp)
                for _t, _entries in hist.items():
                    financials.setdefault(_t, []).extend(_entries)
        unavailable = metrics_without_any_data(check_metrics, financials)
        if unavailable:
            raise ValueError(
                "以下指标在最新报告期没有任何数据，无法执行筛选："
                + "、".join(unavailable)
                + "。请修改选股标准（改用可用指标或定性标准）后重试。"
            )

        _attach_financial_types(pool, financials)
        industry_rank = compute_industry_percentiles(pool, financials)
        for cand in pool:
            info = industry_rank.get(cand["ticker"], {})
            cand["industry_percentiles"] = info.get("industry_percentiles") or {}
            cand["industry_score"] = float(info.get("industry_score") or 0.5)

        # v5 绝对估值锚：拉一次最新 10 年国债收益率注入候选（run 内单值，
        # 缺失 → earnings_yield_spread 指标缺失，量化规则按 missing_data_policy 处理）
        if pool:
            from screener.ingest import fetch_bond_rate

            bond = await fetch_bond_rate()
            bond_yield = bond.get("cn_10y") if bond else None
            if bond_yield is not None:
                for c in pool:
                    c["bond_yield_10y"] = bond_yield
        excluded_missing: list[dict] = []
        if run.mode == "presets" and run.combine_mode == "union":
            # union：每个预设独立初筛 → 票数排名（hits ↓ → score ↓ → 市值 ↓）
            from screener.compose import evaluate_quant_rules_by_preset

            union_map = evaluate_quant_rules_by_preset(
                pool, presets, financials, collect_excluded=excluded_missing
            )
            spot_by_ticker = {c["ticker"]: c for c in pool}
            ranked = sorted(
                union_map.values(),
                key=lambda e: (
                    e["hits"],
                    e["score"],
                    spot_by_ticker.get(e["ticker"], {}).get("industry_score") or 0.0,
                    spot_by_ticker.get(e["ticker"], {}).get("market_cap") or 0.0,
                ),
                reverse=True,
            )
            combined = [{**spot_by_ticker[e["ticker"]], **e} for e in ranked]
            candidates = screening.cap_by_industry(
                combined,
                settings.SCREENER_MAX_PER_INDUSTRY,
                rules.get("candidate_limit", 50),
            )
            # union 分支的 by-preset near-miss 已删除，如需恢复另立项；
            # 此处不产出 union 擦边候选。
        else:
            eval_pool = pool
            scope = rules.get("sector_scope", "all") if run.mode == "presets" else "all"
            if scope != "all":
                from screener.industry import candidate_matches_scope

                eval_pool = [c for c in pool if candidate_matches_scope(c, scope)]
            passed, excluded_missing = screening.evaluate_quant_rules(
                eval_pool, rules.get("quant_rules", []), financials
            )
            ranked = screening.rank_candidates(passed, limit=len(passed))
            candidates = screening.cap_by_industry(
                ranked,
                settings.SCREENER_MAX_PER_INDUSTRY,
                rules.get("candidate_limit", 50),
            )
        run.candidate_count = len(candidates)
        # 中间提交：前端轮询在运行期间能看到 candidate_count（不再经过 judging 状态）
        await db.flush()
        await db.commit()

        # ③ 确定性判定 + 事实检查（零 LLM）：判定由 _auto_pass_judgement
        # 按 fail/not_found/pass 三态合成。company_id 循环外一次批量解析。
        knowledge = _create_knowledge(db) if fact_checks else None
        from screener.fact_checks import run_fact_checks

        company_ids = (
            await _resolve_company_ids(db, [c["ticker"] for c in candidates]) if fact_checks else {}
        )
        # 红旗增速输入：候选层小查询（应收/存货同比），metric 缺数 → 检查 not_found
        fact_needs_growth = any(
            fc.get("check") in ("receivable_divergence", "inventory_divergence")
            for fc in fact_checks
        )
        growth_map: dict[str, dict[str, float]] = {}
        if fact_needs_growth and candidates:
            growth_map = await _growth_inputs(
                db, [c["ticker"] for c in candidates], _year, _period
            )
        # 质押快照（v4-T6a）：候选层一次 IN 查询；不在表 = 无质押 = pass
        fact_needs_pledge = any(fc.get("check") == "pledge_ratio" for fc in fact_checks)
        pledge_map: dict[str, float] = {}
        if fact_needs_pledge and candidates:
            from market.models import StockPledge

            pledge_rows = (
                await db.execute(
                    select(StockPledge.ticker, StockPledge.pledge_ratio).where(
                        StockPledge.ticker.in_([c["ticker"] for c in candidates])
                    )
                )
            ).all()
            pledge_map = {t: r for t, r in pledge_rows}

        judgements: list[dict] = []
        for cand in candidates:
            if fact_checks:
                fin = _latest_financials(financials.get(cand["ticker"], []))
                for gname, gval in growth_map.get(cand["ticker"], {}).items():
                    # 自算营收增速仅作 yjbb revenue_growth 缺失时的 fallback
                    fin.setdefault(gname, gval)
                # 质押检查走 financials dict 传递（与 cash_coverage 同通道）
                if fact_needs_pledge:
                    fin.setdefault("pledge_ratio", pledge_map.get(cand["ticker"]))
                fact_results = await run_fact_checks(
                    fact_checks,
                    knowledge,
                    company_ids.get(cand["ticker"]),
                    fin,
                    financial_type=cand.get("financial_type"),
                )
            else:
                fact_results = []
            judgements.append(_auto_pass_judgement(cand, fact_results))
        # 幂等：任务被中断后重试会重跑整段，先清掉上一次已落库的判定，
        # 否则同一 run 会出现重复判定（曾出现 46 候选 92 条判定）
        await db.execute(delete(ScreenerJudgement).where(ScreenerJudgement.run_id == run.id))
        for j in judgements:
            db.add(ScreenerJudgement(run_id=run.id, **j))
        await db.flush()

        # ④ 报告落盘 + 收尾（附轮次对比：取同口径上一轮已完成 run 的推荐集合）
        prev_recommendations: set[str] | None = None
        prev_finished_at: str | None = None
        prev_row = (
            await db.execute(
                select(ScreenerRun)
                .where(
                    ScreenerRun.id != run.id,
                    ScreenerRun.status == "completed",
                    ScreenerRun.criteria_hash == run.criteria_hash,
                    ScreenerRun.mode == run.mode,
                    ScreenerRun.finished_at.isnot(None),
                )
                .order_by(ScreenerRun.finished_at.desc(), ScreenerRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if prev_row is not None:
            prev_rows = (
                (
                    await db.execute(
                        select(ScreenerJudgement.ticker).where(
                            ScreenerJudgement.run_id == prev_row.id,
                            ScreenerJudgement.recommend.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
            prev_recommendations = set(prev_rows)
            prev_finished_at = (prev_row.finished_at or "")[:10]  # ISO 串截日期，报告标题可读

        # 历史命中率：同口径（criteria_hash + mode）往轮推荐的前瞻跟踪聚合
        outcome_rows: list[dict] = []
        outcome_query = (
            select(
                RunOutcome.horizon,
                RunOutcome.ret,
                RunOutcome.excess,
            )
            .join(ScreenerRun, RunOutcome.run_id == ScreenerRun.id)
            .where(
                ScreenerRun.criteria_hash == run.criteria_hash,
                ScreenerRun.mode == run.mode,
                ScreenerRun.id != run.id,
            )
        )
        outcome_rows = [
            {"horizon": h, "ret": r, "excess": e}
            for h, r, e in (await db.execute(outcome_query)).all()
        ]

        report = build_report(
            {
                "id": str(run.id),
                "candidate_count": run.candidate_count,
                "result_count": sum(1 for j in judgements if j.get("recommend") is True),
                "preset_names": rules.get("preset_names", []),
            },
            judgements,
            run.criteria_text,
            excluded_missing,
            financial_asof=_financial_asof(financials),
            spot_taken_at=spot_taken_at,
            pool_stats=pool_stats,
            has_qualitative=bool(fact_checks),
            prev_recommendations=prev_recommendations,
            prev_finished_at=prev_finished_at,
            outcome_rows=outcome_rows,
        )
        path = report_path_for(str(run.id))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")

        run.result_count = sum(1 for j in judgements if j.get("recommend") is True)
        run.report_path = str(path)
        run.status = "completed"
        run.finished_at = _now()
        await EventLogger(db).record(
            source="screener",
            event_type="screener.completed",
            entity_type="screener_run",
            entity_id=str(run.id),
            summary=f"选股完成：候选 {run.candidate_count}，推荐 {run.result_count}",
        )
    except Exception as e:  # noqa: BLE001 — 全链路兜底：失败要可见
        run.status = "failed"
        run.error = str(e)
        run.finished_at = _now()
        logger.exception("选股运行失败 %s", run_id)
        await EventLogger(db).record(
            source="screener",
            event_type="screener.failed",
            entity_type="screener_run",
            entity_id=str(run.id),
            summary=str(e)[:500],
        )
    await db.flush()
    await db.commit()
    return run


class ScreenerService:
    """DI 容器薄包装 — 路由经容器取用（session 与请求一致）。"""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def trigger_run(self, params: dict) -> ScreenerRun | None:
        return await trigger_run(self.db, params)


async def run_screener_by_id(run_id: str) -> None:
    """后台任务/测试入口 — 自管 session 执行一次筛选。"""
    from core.database import managed_session

    async with managed_session() as session:
        await run_screener(session, uuid.UUID(run_id))
        await session.commit()
