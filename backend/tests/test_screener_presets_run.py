"""presets 模式运行管线单测 — union 排名、确定性初筛（运行链路零 LLM）。"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from screener.models import CriteriaPreset, ScreenerJudgement
from screener.service import run_screener, trigger_run

SPOT = [
    {
        "ticker": "600519",
        "name": "贵州茅台",
        "price": 1500.0,
        "turnover": 0.3,
        "market_cap": 1.88e12,
    },
    {"ticker": "300750", "name": "宁德时代", "price": 200.0, "turnover": 1.0, "market_cap": 8.8e11},
]


@pytest.fixture
def screener_env(monkeypatch):
    """mock 全市场快照（无 LLM 桩 — 运行链路已零 LLM）。"""

    async def _spot():
        return SPOT

    monkeypatch.setattr("screener.screening.fetch_market_spot", _spot)

    # 单测不做真实财务数据补采（网络 + 会改变“空财务数据”的断言）
    async def _no_ingest(db, needed):
        return False

    monkeypatch.setattr("screener.service._ensure_market_data", _no_ingest)


async def _builtin_ids(db: AsyncSession, tags: list[str]) -> list:
    """按 style_tag 取内置预设 ID。

    v4-T5：failed 预设（core/growth/garp）种子默认禁用。管线测试仍需用
    它们的规则验证运行逻辑，这里临时激活（仅测试库行内，不回写种子）；
    trigger_run 的禁用拦截由 test_screener_presets_api.py 的
    test_trigger_inactive_preset_422 单独覆盖。
    """
    rows = (
        (
            await db.execute(
                select(CriteriaPreset).where(
                    CriteriaPreset.is_builtin.is_(True), CriteriaPreset.style_tag.in_(tags)
                )
            )
        )
        .scalars()
        .all()
    )
    for r in rows:
        if not r.is_active:
            r.is_active = True
    await db.flush()
    return [r.id for r in rows], {r.style_tag: r for r in rows}


async def test_presets_mode_end_to_end(test_session: AsyncSession, screener_env, monkeypatch):
    """presets 模式端到端：落库字段、零翻译、union 候选带命中预设。"""
    from market.models import FinancialMetric
    from screener.service import _latest_fiscal

    _, year, period = _latest_fiscal()
    for t in ("600519", "300750"):
        for metric, value in (
            # roe_ttm = TTM 归母净利 / 平均归母净资产：eps/bvps 反推总股本与归母净资产
            ("eps", 5.0),
            ("bvps", 30.0),
            ("roic", 15.0),
            ("net_margin", 30.0),
            # cfo_to_ni > 0.8：5e10 / 5e10 = 1.0
            ("operating_cash_flow", 5e10),
            ("debt_to_equity", 30.0),
            # GARP pe<40：两票 PE 分别约 18.8 / 8.8
            ("net_income", 5e10),
        ):
            test_session.add(
                FinancialMetric(
                    ticker=t,
                    metric_name=metric,
                    metric_value=value,
                    fiscal_year=year,
                    fiscal_period=period,
                )
            )
    await test_session.flush()

    ids, by_tag = await _builtin_ids(test_session, ["core", "garp"])

    run = await trigger_run(
        test_session,
        params={"mode": "presets", "pool": "all", "preset_ids": ids, "combine": "union"},
    )
    assert run is not None
    assert run.mode == "presets"
    assert run.preset_ids == [str(i) for i in ids]
    assert run.combine_mode == "union"
    assert run.pool_override == "all"

    done = await run_screener(test_session, run.id)
    await test_session.flush()
    assert done.status == "completed"

    judgements = (
        (
            await test_session.execute(
                select(ScreenerJudgement).where(ScreenerJudgement.run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    # 财务数据齐备 → 两只票同时命中 core/garp → 2 候选、2 条深判
    assert done.candidate_count == 2
    assert len(judgements) == 2
    for j in judgements:
        assert set(j.snapshot["presets"]) == {"核心资产", "质量价值 GARP"}
        assert j.snapshot["hits"] == 2
    # run.rules 记录组装结果与来源预设
    assert set(done.rules["preset_names"]) == {"核心资产", "质量价值 GARP"}
    assert done.rules["combine"] == "union"


async def test_presets_mode_without_financial_data_fails_explicitly(
    test_session: AsyncSession, screener_env, monkeypatch
):
    """所需指标全市场无数据 → run 明确失败并报出指标名，不再静默产出 0 候选。"""
    ids, _ = await _builtin_ids(test_session, ["core"])
    run = await trigger_run(
        test_session,
        params={"mode": "presets", "pool": "all", "preset_ids": ids, "combine": "union"},
    )
    done = await run_screener(test_session, run.id)
    assert done.status == "failed"
    assert "没有任何数据" in (done.error or "")
    # 报出的是缺失的底层指标（roe_ttm 依赖的 bvps/eps/roic 等）
    assert "bvps" in (done.error or "")
    assert "roic" in (done.error or "")


async def test_quant_only_preset_skips_llm(test_session: AsyncSession, screener_env, monkeypatch):
    """预设没有定性条目时，确定性初筛就是结论（运行链路零 LLM，判定照常落库）。"""
    from market.models import FinancialMetric
    from screener.service import _latest_fiscal

    _, year, period = _latest_fiscal()
    for t in ("600519", "300750"):
        for metric, value in (
            ("eps", 5.0),
            ("bvps", 30.0),
            ("roic", 15.0),
            ("net_margin", 30.0),
            ("operating_cash_flow", 5e10),
            ("debt_to_equity", 30.0),
            ("net_income", 5e10),
        ):
            test_session.add(
                FinancialMetric(
                    ticker=t,
                    metric_name=metric,
                    metric_value=value,
                    fiscal_year=year,
                    fiscal_period=period,
                )
            )
    await test_session.flush()

    ids, _ = await _builtin_ids(test_session, ["core"])
    run = await trigger_run(
        test_session,
        params={"mode": "presets", "pool": "all", "preset_ids": ids, "combine": "union"},
    )

    done = await run_screener(test_session, run.id)
    assert done.status == "completed"
    assert done.candidate_count == 2
    assert done.result_count == 2

    judgements = (
        (
            await test_session.execute(
                select(ScreenerJudgement).where(ScreenerJudgement.run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    assert all(j.recommend is True for j in judgements)
    assert all(j.verdict == "recommend" for j in judgements)
    assert all(j.confidence is None for j in judgements)  # confidence 已退役


async def test_presets_union_with_financials(test_session: AsyncSession, screener_env, monkeypatch):
    """灌入财务数据后 union 初筛：候选带 hits/presets（深判 snapshot 透出）。"""
    from market.models import FinancialMetric

    # union 模式会做全市场 bs/cf 灌库（真实 akshare 子进程）— 测试中 mock 掉
    async def _noop_ingest(db, date: str | None = None) -> int:
        return 0

    monkeypatch.setattr("screener.ingest.ingest_marketwide_bs_cf", _noop_ingest)
    ids, by_tag = await _builtin_ids(test_session, ["cycle"])  # 周期反转只看市值+负债率
    # 报告期动态取最新已披露期：硬编码年份/季度会随季度滚动腐烂
    from screener.service import _latest_fiscal

    _, fiscal_year, fiscal_period = _latest_fiscal()
    # 周期反转 pb<2.5：PB = 不复权收盘价 / 归母每股净资产（bvps）
    for t, bvps in (("600519", 700.0), ("300750", 90.0)):
        for metric, value in (
            ("debt_to_equity", 30.0),
            ("bvps", bvps),  # 1500/700=2.14、200/90=2.22，均 <2.5
        ):
            test_session.add(
                FinancialMetric(
                    ticker=t,
                    metric_name=metric,
                    metric_value=value,
                    fiscal_year=fiscal_year,
                    fiscal_period=fiscal_period,
                )
            )
    await test_session.flush()

    run = await trigger_run(
        test_session,
        params={"mode": "presets", "pool": "all", "preset_ids": ids, "combine": "union"},
    )
    done = await run_screener(test_session, run.id)
    assert done.status == "completed"
    assert done.candidate_count == 2

    judgements = (
        (
            await test_session.execute(
                select(ScreenerJudgement).where(ScreenerJudgement.run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(judgements) == 2
    for j in judgements:
        assert j.snapshot["presets"] == ["周期反转"]
        assert j.snapshot["hits"] == 1


async def test_trigger_unknown_preset_raises(test_session: AsyncSession):
    """preset_ids 含不存在的预设 → ValueError（路由层转 422）。"""
    import uuid as _uuid

    with pytest.raises(ValueError, match="预设"):
        await trigger_run(
            test_session,
            params={
                "mode": "presets",
                "pool": "all",
                "preset_ids": [_uuid.uuid4()],
                "combine": "union",
            },
        )


async def test_trigger_invalid_pool_raises(test_session: AsyncSession):
    """股票池白名单外取值 → ValueError（路由层转 422），不落 run。"""
    from screener.models import ScreenerRun

    ids, _ = await _builtin_ids(test_session, ["cycle"])
    before = len((await test_session.execute(select(ScreenerRun))).scalars().all())
    with pytest.raises(ValueError, match="股票池"):
        await trigger_run(
            test_session,
            params={
                "mode": "presets",
                "pool": "bogus",
                "preset_ids": ids,
                "combine": "union",
            },
            enqueue=False,
        )
    after = len((await test_session.execute(select(ScreenerRun))).scalars().all())
    assert after == before


@pytest.mark.parametrize("pool", ["all", "main", "chinext", "star"])
async def test_trigger_accepts_valid_pools(test_session: AsyncSession, pool: str):
    ids, _ = await _builtin_ids(test_session, ["cycle"])
    run = await trigger_run(
        test_session,
        params={"mode": "presets", "pool": pool, "preset_ids": ids, "combine": "union"},
        enqueue=False,
    )
    assert run is not None
    assert run.pool_override == pool


async def test_trigger_concurrent_integrity_error_returns_none(
    test_session: AsyncSession, monkeypatch
):
    """并发触发：active 检查通过后另一事务已写入 active run，flush 撞唯一索引 → None(409)。"""
    from screener.models import ScreenerRun

    ids, _ = await _builtin_ids(test_session, ["cycle"])
    active = ScreenerRun(
        criteria_hash="h",
        criteria_text="t",
        mode="presets",
        preset_ids=[str(i) for i in ids],
        combine_mode="union",
        pool_override="all",
    )
    test_session.add(active)
    await test_session.commit()
    active_id = active.id

    orig_execute = test_session.execute

    async def racing_execute(stmt, *args, **kwargs):
        # 模拟竞态窗口：active 查询看不到另一事务刚提交的 active run
        if "screener_runs.status IN" in str(stmt):

            class _NoActive:
                def scalar_one_or_none(self):
                    return None

            return _NoActive()
        return await orig_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(test_session, "execute", racing_execute)

    result = await trigger_run(
        test_session,
        params={"mode": "presets", "pool": "all", "preset_ids": ids, "combine": "union"},
        enqueue=False,
    )

    assert result is None
    rows = (await orig_execute(select(ScreenerRun))).scalars().all()
    assert [r.id for r in rows] == [active_id]
