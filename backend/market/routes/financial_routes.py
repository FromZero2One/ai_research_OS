"""Financial endpoints — financial metrics query and ingestion."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from core.container import Container
from core.database import get_container

router = APIRouter(prefix="/market", tags=["Market Center"])


@router.get("/financials/{ticker}")
async def get_financials(
    ticker: str,
    metric: str | None = None,
    fiscal_year: int | None = None,
    container: Container = Depends(get_container),
):
    """Get financial metrics. PG first; misses fall back to akshare subprocess (A-stock/HK)."""
    svc = container.financial_service
    metrics = await svc.get_financials(ticker, metric, fiscal_year)
    return {
        "ticker": ticker.upper(),
        "count": len(metrics),
        "metrics": [m.as_dict() for m in metrics],
    }
