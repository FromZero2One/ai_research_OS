"""Screener 运行 API — 触发、历史、详情、报告、调度。"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from core.container import Container
from core.database import get_container
from core.exceptions import NotFoundError
from screener.models import ScreenerJudgement, ScreenerRun
from screener.periods import period_key
from screener.registry import DATA_QUALITY_METRICS as _DQ_METRICS
from screener.service import ACTIVE_STATUSES

router = APIRouter(tags=["Screener"])


def _public_report_path(path_str: str | None) -> str | None:
    """内部绝对路径 → 相对 backend/ 的公开路径（不向客户端暴露本机绝对路径）。"""
    if not path_str:
        return None
    from pathlib import Path

    path = Path(path_str)
    backend_dir = Path(__file__).resolve().parents[2]
    try:
        return path.resolve().relative_to(backend_dir).as_posix()
    except ValueError:
        return path.name


class TriggerParams(BaseModel):
    """POST /runs 必填 body — presets 是唯一运行入口（freeform 已删除）。"""

    mode: Literal["presets"]
    pool: Literal["all", "main", "chinext", "star"] = "all"
    preset_ids: list[str] = Field(min_length=1)
    combine: Literal["union"] = "union"


@router.get("/data-quality")
async def data_quality(container: Container = Depends(get_container)):
    """选股前置数据质量：最新财务期/指标覆盖、行情覆盖与告警。"""
    from sqlalchemy import func
    from sqlalchemy import select as sa_select

    from market.models import FinancialMetric, StockListing, StockPrice

    db = container.session

    periods = (
        await db.execute(
            sa_select(FinancialMetric.fiscal_year, FinancialMetric.fiscal_period).distinct()
        )
    ).all()
    latest = max(
        periods,
        key=lambda p: period_key(p[0], p[1]),
        default=None,
    )
    financial: dict = {"period": None, "tickers": 0, "metrics": {}}
    if latest is not None:
        year, period = latest
        financial["period"] = f"{year}{period}"
        financial["tickers"] = int(
            (
                await db.execute(
                    sa_select(func.count(func.distinct(FinancialMetric.ticker))).where(
                        FinancialMetric.fiscal_year == year,
                        FinancialMetric.fiscal_period == period,
                    )
                )
            ).scalar()
            or 0
        )
        counts = dict(
            (
                await db.execute(
                    sa_select(
                        FinancialMetric.metric_name,
                        func.count(func.distinct(FinancialMetric.ticker)),
                    )
                    .where(
                        FinancialMetric.fiscal_year == year,
                        FinancialMetric.fiscal_period == period,
                        FinancialMetric.metric_name.in_(_DQ_METRICS),
                    )
                    .group_by(FinancialMetric.metric_name)
                )
            ).all()
        )
        total = financial["tickers"] or 1
        financial["metrics"] = {
            key: {
                "count": int(counts.get(key, 0)),
                "coverage": round(counts.get(key, 0) / total, 4),
            }
            for key in _DQ_METRICS
        }

    company_count = int(
        (
            await db.execute(
                sa_select(func.count())
                .select_from(StockListing)
                .where(StockListing.delist_date.is_(None))
            )
        ).scalar()
        or 0
    )
    bar_subq = (
        sa_select(StockPrice.ticker)
        .group_by(StockPrice.ticker)
        .having(func.count() >= 200)
        .subquery()
    )
    bars_count = int(
        (await db.execute(sa_select(func.count()).select_from(bar_subq))).scalar() or 0
    )
    last_price_date = (await db.execute(sa_select(func.max(StockPrice.date)))).scalar()

    price_coverage = round(bars_count / company_count, 4) if company_count else 0.0
    warnings: list[str] = []
    if company_count and price_coverage < 0.5:
        warnings.append(
            f"行情覆盖偏低（{bars_count}/{company_count} 只具备 ≥200 根日线），"
            "推荐后表现与回测样本会不足"
        )
    if latest is None:
        warnings.append("财务指标库为空：无法执行量化初筛")

    return {
        "financial": financial,
        "prices": {
            "companies": company_count,
            "tickers_with_200_bars": bars_count,
            "coverage": price_coverage,
            "last_price_date": last_price_date.isoformat() if last_price_date else None,
        },
        "warnings": warnings,
    }


@router.post("/runs", status_code=201)
async def trigger_run(
    container: Container = Depends(get_container),
    params: TriggerParams = ...,
):
    """触发一次智能选股（presets 模式，持久后台任务）。已有进行中的运行 → 409。

    body 必填且 mode="presets"；缺 body / 非法字段 → 422。
    """
    try:
        run = await container.screener_service.trigger_run(params.model_dump())
    except ValueError as e:
        return JSONResponse(status_code=422, content={"error": str(e)})
    if run is None:
        return JSONResponse(
            status_code=409, content={"error": "已有筛选进行中，请等待完成后再触发"}
        )
    return {
        "id": str(run.id),
        "status": run.status,
        "criteria_hash": run.criteria_hash,
        "mode": run.mode,
        "combine": run.combine_mode,
    }


@router.get("/runs")
async def list_runs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    container: Container = Depends(get_container),
):
    """运行历史（最新在前，支持 limit/offset 分页）。"""
    db = container.session
    total = int((await db.execute(select(func.count()).select_from(ScreenerRun))).scalar() or 0)
    runs = (
        (
            await db.execute(
                select(ScreenerRun)
                .order_by(ScreenerRun.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "runs": [
            {
                "id": str(r.id),
                "status": r.status,
                "criteria_hash": r.criteria_hash,
                "candidate_count": r.candidate_count,
                "result_count": r.result_count,
                "report_path": _public_report_path(r.report_path),
                "error": r.error,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "finished_at": r.finished_at,
            }
            for r in runs
        ],
    }


@router.get("/runs/{run_id}")
async def get_run(run_id: uuid.UUID, container: Container = Depends(get_container)):
    """运行详情 + 候选判定结果列表。"""
    db = container.session
    run = (
        await db.execute(select(ScreenerRun).where(ScreenerRun.id == run_id))
    ).scalar_one_or_none()
    if run is None:
        raise NotFoundError("ScreenerRun", str(run_id))
    judgements = (
        (
            await db.execute(
                select(ScreenerJudgement)
                .where(ScreenerJudgement.run_id == run_id)
                .order_by(ScreenerJudgement.created_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        "id": str(run.id),
        "status": run.status,
        "criteria_hash": run.criteria_hash,
        "rules": run.rules,
        "candidate_count": run.candidate_count,
        "result_count": run.result_count,
        "report_path": _public_report_path(run.report_path),
        "error": run.error,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "judgements": [
            {
                "ticker": j.ticker,
                "name": j.name,
                "recommend": j.recommend,
                "verdict": j.verdict,
                "reasons": j.reasons,
                "criteria_hits": j.criteria_hits,
                "snapshot": j.snapshot,
                "status": j.status,
                "error": j.error,
            }
            for j in judgements
        ],
    }


@router.get("/schedule")
async def get_schedule():
    """定时选股配置与调度状态（配置项只读，来自环境变量）。

    选股由统一日更管道（daily_pipeline，工作日 18:00）在行情/财务更新后触发；
    ``job`` 指向该管道任务的下次运行时间，``schedule`` 为其 cron。
    """
    from core.config import settings
    from core.scheduler import get_scheduler_status

    status = get_scheduler_status()
    job = next(
        (j for j in status.get("jobs", []) if j.get("id") == "daily_pipeline"),
        None,
    )
    return {
        "scheduler_running": status.get("running", False),
        "job": job,
        "schedule": settings.DAILY_PIPELINE_SCHEDULE,
        "presets": [
            t.strip() for t in (settings.SCREENER_SCHEDULE_PRESETS or "").split(",") if t.strip()
        ],
    }


@router.post("/schedule/run", status_code=202)
async def run_schedule_now(container: Container = Depends(get_container)):
    """立即运行定时选股：后台协程直跑（task_manager 退役）。已有进行中的运行 → 409。"""
    from core import background
    from pipeline.screener_schedule import scheduled_screener_update

    db = container.session
    active = (
        await db.execute(
            select(ScreenerRun).where(ScreenerRun.status.in_(ACTIVE_STATUSES)).limit(1)
        )
    ).scalar_one_or_none()
    if active:
        return JSONResponse(status_code=409, content={"error": "定时选股已在运行"})
    background.spawn_bg(scheduled_screener_update())
    return {"status": "queued"}


@router.get("/latest-report")
async def get_latest_report(container: Container = Depends(get_container)):
    """最近一次 completed run 的报告 markdown（前端直载；无则 404）。"""
    from pathlib import Path

    db = container.session
    run = (
        await db.execute(
            select(ScreenerRun)
            .where(ScreenerRun.status == "completed")
            .order_by(ScreenerRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if run is None or not run.report_path:
        raise NotFoundError("ScreenerReport", "latest")
    path = Path(run.report_path)
    if not path.exists():
        raise NotFoundError("ScreenerReport", str(run.id))
    return {"run_id": str(run.id), "report": path.read_text(encoding="utf-8")}


@router.get("/runs/{run_id}/report")
async def get_report(run_id: uuid.UUID, container: Container = Depends(get_container)):
    """报告 markdown 原文。"""
    from pathlib import Path

    db = container.session
    run = (
        await db.execute(select(ScreenerRun).where(ScreenerRun.id == run_id))
    ).scalar_one_or_none()
    if run is None or not run.report_path:
        raise NotFoundError("ScreenerReport", str(run_id))
    path = Path(run.report_path)
    if not path.exists():
        raise NotFoundError("ScreenerReport", str(run_id))
    return {"report": path.read_text(encoding="utf-8")}
