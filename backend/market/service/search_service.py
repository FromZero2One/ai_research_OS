"""Stock search service — PG market.stock_listing 表检索。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class SearchService:
    """Search stocks by code/name in market.stock_listing.

    搜索范围是全市场 A 股上市清单（代码 + 名称）。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def search_stocks(self, query: str, limit: int = 20) -> list[dict]:
        """Search stocks by code or name."""
        from market.models import StockListing

        stmt = (
            select(StockListing.ticker, StockListing.name)
            .where(
                StockListing.delist_date.is_(None),
                (StockListing.ticker.ilike(f"%{query}%")) | (StockListing.name.ilike(f"%{query}%")),
            )
            .limit(limit)
        )
        rows = await self.session.execute(stmt)
        return [{"symbol": ticker, "name": name or ""} for ticker, name in rows.all()]
