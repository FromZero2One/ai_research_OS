"""Scheduler API routes — status check, manual job trigger."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from core.scheduler import get_scheduler_status, submit_job

router = APIRouter(prefix="/scheduler", tags=["Scheduler"])


@router.get("/status")
async def scheduler_status():
    """Get scheduler status and registered jobs."""
    return get_scheduler_status()


@router.post("/run/{job_name}", status_code=202)
async def trigger_job(job_name: str):
    """Manually trigger a scheduled job by name (non-blocking background coroutine)."""
    result = submit_job(job_name)
    if result["status"] == "error":
        return JSONResponse(status_code=404, content=result)
    if result["status"] == "skipped":
        return JSONResponse(status_code=409, content=result)
    return result
