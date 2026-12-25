"""验收 ① 断网等价性：已落库快照 + 完整财务 → 断网完成一轮内置预设选股，结果与基线一致。

断网模拟：
- ``market.akshare_executor._run_subprocess`` 抛 AssertionError（阻断全部 akshare 子进程）；
- ``httpx.AsyncClient`` 构造抛 AssertionError（阻断所有 HTTP 请求）。
若链路仍尝试触网，调用计数会非 0 / 抛错，测试失败。
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from market.models import FinancialMetric
from market.snapshot import upsert_stock_snapshot
from screener.models import CriteriaPreset, ScreenerJudgement
from screener.service import _latest_fiscal, run_screener, trigger_run

SNAPSHOT_DATE = dt.date(2026, 12, 16)
SNAPSHOT_ROWS = [
    {
        "ticker": "600519",
        "name": "贵州茅台",
        "price": 1500.0,
        "turnover": 0.3,
        "market_cap": 1.88e12,
        "float_market_cap": 1.88e12,
    },
    {
        "ticker": "300750",
        "name": "宁德时代",
        "price": 200.0,
        "turnover": 1.0,
        "market_cap": 8.8e11,
        "float_market_cap": 7.5e11,
    },
]


async def _seed_snapshot_and_financials(session: AsyncSession) -> None:
    await upsert_stock_snapshot(session, SNAPSHOT_DATE, SNAPSHOT_ROWS)
    _, year, period = _latest_fiscal()
    periods = list(dict.fromkeys(((year, period), (year - 1, period), (year - 1, "Q4"))))
    base_metrics = {
        "debt_to_equity": 30.0,
        "net_income": 5e10,
        "revenue": 3e11,
        "operating_cash_flow": 5e10,
        "fcff": 1e10,
        "roic": 15.0,
        "eps": 5.0,
        "accounts_receivable": 1e9,
        "inventory": 1e9,
        "total_assets": 1e11,
    }
    for ticker, bvps in (("600519", 700.0), ("300750", 90.0)):
        metrics = {**base_metrics, "bvps": bvps}
        for fy, fp in periods:
            for name, value in metrics.items():
                session.add(
                    FinancialMetric(
                        ticker=ticker,
                        metric_name=name,
                        metric_value=value,
                        fiscal_year=fy,
                        fiscal_period=fp,
                    )
                )
    await session.flush()


async def _cycle_preset_ids(db: AsyncSession) -> list:
    rows = (
        (
            await db.execute(
                select(CriteriaPreset).where(
                    CriteriaPreset.is_builtin.is_(True),
                    CriteriaPreset.style_tag == "cycle",
                )
            )
        )
        .scalars()
        .all()
    )
    return [r.id for r in rows]


def _block_network(monkeypatch) -> dict[str, int]:
    calls = {"subprocess": 0, "httpx": 0}

    def _boom_subprocess(*args, **kwargs):
        calls["subprocess"] += 1
        raise AssertionError("offline: akshare subprocess must not be called")

    class _BoomClient:
        def __init__(self, *args, **kwargs):
            calls["httpx"] += 1
            raise AssertionError("offline: httpx.AsyncClient must not be called")

    monkeypatch.setattr("market.akshare_executor._run_subprocess", _boom_subprocess)
    monkeypatch.setattr("httpx.AsyncClient", _BoomClient)
    return calls


async def _run_cycle(db: AsyncSession, preset_ids: list):
    run = await trigger_run(
        db,
        params={"mode": "presets", "pool": "all", "preset_ids": preset_ids, "combine": "union"},
        enqueue=False,
    )
    assert run is not None
    return await run_screener(db, run.id)


async def _judgement_rows(db: AsyncSession, run_id) -> list[tuple]:
    rows = (
        (await db.execute(select(ScreenerJudgement).where(ScreenerJudgement.run_id == run_id)))
        .scalars()
        .all()
    )
    return sorted(
        (
            r.ticker,
            r.name,
            r.recommend,
            r.verdict,
            r.snapshot.get("score"),
            r.snapshot.get("hits"),
            tuple(r.snapshot.get("presets") or []),
        )
        for r in rows
    )


async def test_offline_screener_completes_and_matches_baseline(test_session, monkeypatch):
    await _seed_snapshot_and_financials(test_session)
    preset_ids = await _cycle_preset_ids(test_session)
    assert preset_ids, "内置「周期反转」预设应存在"

    calls = _block_network(monkeypatch)

    offline_run = await _run_cycle(test_session, preset_ids)

    assert offline_run.status == "completed", offline_run.error
    assert offline_run.candidate_count == 2
    assert offline_run.result_count == 2
    assert calls == {"subprocess": 0, "httpx": 0}
    offline_rows = await _judgement_rows(test_session, offline_run.id)
    assert [r[0] for r in offline_rows] == ["300750", "600519"]

    report = Path(offline_run.report_path).read_text(encoding="utf-8")
    assert "本地快照（交易日 2026-12-16）" in report
    assert "缓存" not in report

    # 基线：同一批快照数据直接喂给选股（等价于旧直供路径），结果集应与本地快照路径一致
    async def _baseline_spot(db=None):
        return [dict(row) for row in SNAPSHOT_ROWS], SNAPSHOT_DATE

    monkeypatch.setattr("screener.screening.fetch_market_spot", _baseline_spot)
    baseline_run = await _run_cycle(test_session, preset_ids)
    assert baseline_run.status == "completed", baseline_run.error
    baseline_rows = await _judgement_rows(test_session, baseline_run.id)

    assert offline_rows == baseline_rows
    assert calls == {"subprocess": 0, "httpx": 0}
