"""APScheduler-based task scheduler — daily market data, observation cycle, etc.

Wired into api/app.py lifespan: starts on boot, shuts down gracefully.
Jobs are registered from settings; each logs its execution via EventLogger.
Failures are written to the audit trail (core.event_log) and kept in an
in-memory last_results map exposed via get_scheduler_status — silent job
breaks must not persist for weeks unnoticed.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from core.config import settings
from core.database import managed_session
from core.event_service import EventLogger
from core.logging import logger

# ── Job registry ────────────────────────────────────────────────────

_jobs: dict[str, Callable[[], Awaitable[Any]]] = {}
_scheduler: AsyncIOScheduler | None = None
# in-memory last outcome per job: {job: {status, finished_at, duration_ms, error}}
_last_results: dict[str, dict[str, Any]] = {}
_running_jobs: set[str] = set()


def register_job(name: str, func: Callable[[], Awaitable[Any]]) -> None:
    """Register an async job function by name."""
    _jobs[name] = func
    logger.debug("Scheduler job registered: %s", name)


async def run_job(name: str) -> dict[str, Any]:
    """Execute a registered job by name, returning its result.

    Every outcome (ok/error) lands in _last_results; errors additionally
    write an audit event so failures are visible outside logs.
    同一 job 正在运行时直接跳过（手动触发与定时触发共用并发保护）。
    """
    func = _jobs.get(name)
    if not func:
        logger.warning("Scheduler job not found: %s", name)
        return {"status": "error", "message": f"Job '{name}' not found"}
    if name in _running_jobs:
        logger.warning("Scheduler job already running, skipped: %s", name)
        return {"status": "skipped", "job": name, "message": f"Job '{name}' is already running"}
    _running_jobs.add(name)
    started = time.monotonic()
    try:
        logger.info("Scheduler job starting: %s", name)
        result = await func()
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.info("Scheduler job completed: %s", name)
        _last_results[name] = {
            "status": "ok",
            "finished_at": datetime.now(UTC).isoformat(),
            "duration_ms": duration_ms,
            "error": None,
        }
        return {"status": "ok", "job": name, "result": result}
    except Exception as e:
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.error("Scheduler job failed: %s — %s", name, e)
        _last_results[name] = {
            "status": "error",
            "finished_at": datetime.now(UTC).isoformat(),
            "duration_ms": duration_ms,
            "error": str(e),
        }
        try:
            async with managed_session() as session:
                await EventLogger(session).record(
                    source="scheduler",
                    event_type="job_failed",
                    entity_type="job",
                    entity_id=name,
                    summary=f"调度任务失败: {name}: {e}",
                    payload={"job": name, "error": str(e), "duration_ms": duration_ms},
                )
        except Exception as log_err:  # noqa: BLE001 — 审计失败不影响错误返回
            logger.warning("Failed to write job-failure audit event: %s", log_err)
        return {"status": "error", "job": name, "message": str(e)}
    finally:
        _running_jobs.discard(name)


def submit_job(name: str) -> dict[str, Any]:
    """手动触发：后台协程执行，立即返回 queued（不阻塞 HTTP 请求）。"""
    if name not in _jobs:
        return {"status": "error", "message": f"Job '{name}' not found"}
    if name in _running_jobs:
        return {"status": "skipped", "job": name, "message": f"Job '{name}' is already running"}
    from core import background

    background.spawn_bg(run_job(name))
    return {"status": "queued", "job": name}


def start_scheduler() -> AsyncIOScheduler:
    """Create and start the scheduler, registering configured jobs."""
    global _scheduler
    if _scheduler and _scheduler.running:
        logger.warning("Scheduler already running")
        return _scheduler

    _scheduler = AsyncIOScheduler()
    _scheduler._logger = logger  # Use our logger

    # 统一日更管道（工作日 18:00 收盘后）：行情日更 → 财务刷新 → freshness → 选股。
    # 原 MARKET_DATA_SCHEDULE / FINANCIAL_DATA_SCHEDULE / SCREENER_SCHEDULE 三个
    # 独立 cron 已合并，避免 16:30 选股早于 18:00 日更的错序；子步骤函数仍注册为
    # 手动任务（POST /api/v1/scheduler/run/{job_name}）。
    if hasattr(settings, "DAILY_PIPELINE_SCHEDULE") and settings.DAILY_PIPELINE_SCHEDULE:
        _add_cron_job(
            "daily_pipeline",
            settings.DAILY_PIPELINE_SCHEDULE,
        )

    # Register outcomes backfill (weekdays 8:00, before data-sync window)
    if hasattr(settings, "OUTCOMES_BACKFILL_SCHEDULE") and settings.OUTCOMES_BACKFILL_SCHEDULE:
        _add_cron_job(
            "outcomes_backfill",
            settings.OUTCOMES_BACKFILL_SCHEDULE,
        )

    if _scheduler.get_jobs():
        _scheduler.start()
        logger.info("Scheduler started with %d job(s)", len(_scheduler.get_jobs()))
    else:
        logger.info("Scheduler started — no jobs configured")

    return _scheduler


def _add_cron_job(job_name: str, cron_expr: str) -> None:
    """Add a cron job to the scheduler."""
    if job_name not in _jobs:
        logger.debug("Skipping job %s (not registered)", job_name)
        return

    parts = cron_expr.strip().split()
    if len(parts) != 5:
        logger.warning("Invalid cron expression for %s: %s", job_name, cron_expr)
        return

    _scheduler.add_job(  # type: ignore[union-attr]
        _run_async_job_wrapper(job_name),
        trigger=CronTrigger(
            minute=parts[0],
            hour=parts[1],
            day=parts[2],
            month=parts[3],
            day_of_week=parts[4],
            timezone="Asia/Shanghai",
        ),
        id=job_name,
        name=job_name,
        replace_existing=True,
        max_instances=1,  # 上一次未跑完不并发下一次，防重复写
        coalesce=True,  # 积压的多次触发合并为一次
        misfire_grace_time=300,  # 错过后 5 分钟内仍允许补跑
    )
    logger.info("Scheduled job '%s' at cron '%s'", job_name, cron_expr)


def _run_async_job_wrapper(job_name: str) -> Callable[[], Awaitable[None]]:
    """Wrap a registered job for APScheduler (handles errors gracefully)."""

    async def wrapper() -> None:
        await run_job(job_name)

    return wrapper


def stop_scheduler() -> None:
    """Shut down the scheduler gracefully."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=True)
        logger.info("Scheduler stopped")
    _scheduler = None


def get_scheduler_status() -> dict:
    """Return scheduler status for health/API endpoints.

    Includes the last outcome per job (ok/error, duration, error message)
    so silent failures are visible at a glance.
    """
    if _scheduler and _scheduler.running:
        jobs = _scheduler.get_jobs()
        return {
            "running": True,
            "jobs": [
                {
                    "id": j.id,
                    "next_run": str(j.next_run_time) if j.next_run_time else None,
                    "trigger": str(j.trigger),
                }
                for j in jobs
            ],
            "last_results": dict(_last_results),
        }
    return {"running": False, "jobs": [], "last_results": dict(_last_results)}
