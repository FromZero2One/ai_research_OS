"""数据采集 API — 任务清单、触发、运行记录、日志与取消。"""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from collect import runner
from collect.registry import CATEGORIES
from core.exceptions import NotFoundError
from core.scheduler import get_scheduler_status

router = APIRouter(prefix="/collect", tags=["Data Collection"])


@router.get("/tasks")
async def list_collect_tasks():
    """全部采集任务（含最近一次运行摘要、调度任务的下次运行时间）。"""
    scheduler = get_scheduler_status()
    next_runs = {j["id"]: j.get("next_run") for j in scheduler.get("jobs", [])}
    tasks = await runner.list_tasks()
    for task in tasks:
        task["next_run"] = next_runs.get(task["target"]) if task["kind"] == "job" else None
    return {"categories": CATEGORIES, "tasks": tasks}


@router.get("/runs")
async def list_collect_runs(limit: int = Query(20, ge=1, le=100)):
    """最近的采集运行记录（最新在前，不含日志正文）。"""
    return {"runs": await runner.list_runs(limit)}


@router.get("/runs/{run_id}")
async def get_collect_run(run_id: str):
    """单次运行详情（含实时日志）。"""
    run = await runner.get_run(run_id)
    if run is None:
        raise NotFoundError("CollectRun", run_id)
    return run


@router.post("/tasks/{task_id}/run", status_code=202)
async def run_collect_task(task_id: str):
    """启动采集任务（后台运行，立即返回运行记录）。"""
    try:
        return await runner.start_task(task_id)
    except KeyError:
        raise NotFoundError("CollectTask", task_id) from None
    except RuntimeError as e:
        return JSONResponse(status_code=409, content={"error": "conflict", "detail": str(e)})
    except ValueError as e:
        return JSONResponse(
            status_code=422, content={"error": "validation_error", "detail": str(e)}
        )


@router.post("/runs/{run_id}/cancel")
async def cancel_collect_run(run_id: str):
    """取消正在运行的采集脚本。"""
    try:
        return await runner.cancel_run(run_id)
    except KeyError:
        raise NotFoundError("CollectRun", run_id) from None
    except RuntimeError as e:
        return JSONResponse(status_code=409, content={"error": "conflict", "detail": str(e)})
