"""System status aggregate route — scheduler + screener schedule + data freshness."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from core.container import Container
from core.database import get_container

router = APIRouter(prefix="/system", tags=["System"])


@router.get("/status")
async def system_status(container: Container = Depends(get_container)):
    """系统状态聚合：一次请求返回前端系统页所需的全部摘要。"""
    from core.config import settings
    from core.scheduler import get_scheduler_status

    status = get_scheduler_status()
    job = next(
        (j for j in status.get("jobs", []) if j.get("id") == "daily_pipeline"),
        None,
    )
    freshness = await container.freshness_service.get_overall_stats()
    return {
        "scheduler": status,
        "screener": {
            "schedule": settings.DAILY_PIPELINE_SCHEDULE,
            "presets": [
                t.strip()
                for t in (settings.SCREENER_SCHEDULE_PRESETS or "").split(",")
                if t.strip()
            ],
            "job": job,
        },
        "freshness": freshness,
    }
