"""Freshness endpoint — data quality summary for System status."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from core.container import Container
from core.database import get_container

router = APIRouter(prefix="/market", tags=["Market Center"])


@router.get("/freshness/dashboard")
async def get_quality_dashboard(
    container: Container = Depends(get_container),
):
    """数据质量看板：新鲜度总览 + 各级预警 + 单一数据源依赖检测。"""
    svc = container.freshness_service
    return await svc.get_quality_dashboard()
