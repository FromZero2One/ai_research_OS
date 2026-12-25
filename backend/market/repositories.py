"""Market Center repositories — persistence layer over ORM models.

Concrete repositories map ORM models to/from the domain DTOs defined in
``market.domain``. Services talk to repositories, never to models directly.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import case, desc, func, select
from sqlalchemy import delete as sa_delete
from sqlalchemy.dialects.postgresql import insert as pg_insert

from market.crud import DomainRepository
from market.domain import FinancialMetricEntry, FreshnessEntry, PriceEntry
from market.models import DataFreshness, FinancialMetric, StockPrice

# asyncpg 单条语句最多 32767 个绑定参数：每批 1500 行 × 最多 11 列 = 16500，留足余量
_UPSERT_CHUNK = 1500


class PriceRepository(DomainRepository[StockPrice]):
    """Persistence for stock price data."""

    model = StockPrice

    def to_dto(self, obj: StockPrice) -> PriceEntry:
        return PriceEntry.from_model(obj)

    async def get_for_ticker(
        self,
        ticker: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
    ) -> list[PriceEntry]:
        stmt = select(StockPrice).where(StockPrice.ticker == ticker.upper())
        if start_date:
            stmt = stmt.where(StockPrice.date >= start_date)
        if end_date:
            stmt = stmt.where(StockPrice.date <= end_date)
        stmt = stmt.order_by(desc(StockPrice.date)).limit(limit)
        result = await self.session.execute(stmt)
        return [PriceEntry.from_model(row) for row in result.scalars().all()]

    async def upsert(self, ticker: str, entries: list[PriceEntry]) -> int:
        """Insert rows that don't already exist; returns inserted count."""
        if not entries:
            return 0
        ticker_upper = ticker.upper()
        # 同批重复日期只留最后一条，避免同一语句内命中两次唯一键
        by_date = {e.date: e for e in entries}
        payload = [
            {
                "ticker": ticker_upper,
                "date": e.date,
                "open": e.open,
                "high": e.high,
                "low": e.low,
                "close": e.close,
                "volume": e.volume,
                "adjusted_close": e.adjusted_close,
                "outstanding_share": e.outstanding_share,
                "source": e.source,
                "adj_type": e.adj_type,
            }
            for e in by_date.values()
        ]
        inserted = 0
        for i in range(0, len(payload), _UPSERT_CHUNK):
            stmt = (
                pg_insert(StockPrice)
                .values(payload[i : i + _UPSERT_CHUNK])
                .on_conflict_do_nothing(index_elements=["ticker", "date"])
            )
            result = await self.session.execute(stmt)
            inserted += result.rowcount or 0  # type: ignore[attr-defined]
        return inserted

    async def delete_for_ticker(self, ticker: str) -> int:
        result = await self.session.execute(
            sa_delete(StockPrice).where(StockPrice.ticker == ticker.upper())
        )
        return result.rowcount or 0  # type: ignore[attr-defined]


class FinancialRepository(DomainRepository[FinancialMetric]):
    """Persistence for financial metrics."""

    model = FinancialMetric

    def to_dto(self, obj: FinancialMetric) -> FinancialMetricEntry:
        return FinancialMetricEntry.from_model(obj)

    async def get_for_ticker(
        self,
        ticker: str,
        metric: str | None = None,
        fiscal_year: int | None = None,
        limit: int = 500,
    ) -> list[FinancialMetricEntry]:
        stmt = select(FinancialMetric).where(FinancialMetric.ticker == ticker)
        if metric:
            stmt = stmt.where(FinancialMetric.metric_name == metric)
        if fiscal_year:
            stmt = stmt.where(FinancialMetric.fiscal_year == fiscal_year)
        stmt = stmt.order_by(
            FinancialMetric.fiscal_year.desc(),
            case(
                (FinancialMetric.fiscal_period == "Q1", 1),
                (FinancialMetric.fiscal_period == "Q2", 2),
                (FinancialMetric.fiscal_period == "Semi", 2),
                (FinancialMetric.fiscal_period == "Q3", 3),
                (FinancialMetric.fiscal_period == "Q4", 4),
                (FinancialMetric.fiscal_period == "Annual", 5),
                else_=0,
            ),
            FinancialMetric.fiscal_period,
        ).limit(limit)
        result = await self.session.execute(stmt)
        return [FinancialMetricEntry.from_model(m) for m in result.scalars().all()]

    async def upsert(self, ticker: str, entries: list[FinancialMetricEntry]) -> int:
        """Insert financial metrics that don't already exist; returns inserted count."""
        if not entries:
            return 0
        ticker_upper = ticker.upper()
        # 同批重复 key 只留最后一条
        by_key = {(e.fiscal_year, e.fiscal_period, e.metric_name): e for e in entries}
        payload = [
            {
                "ticker": ticker_upper,
                "fiscal_year": e.fiscal_year,
                "fiscal_period": e.fiscal_period,
                "metric_name": e.metric_name,
                "metric_value": e.metric_value,
                "reported_at": e.reported_at,
                "announcement_date": e.announcement_date,
                "metric_unit": e.metric_unit,
            }
            for e in by_key.values()
        ]
        inserted = 0
        for i in range(0, len(payload), _UPSERT_CHUNK):
            stmt = (
                pg_insert(FinancialMetric)
                .values(payload[i : i + _UPSERT_CHUNK])
                .on_conflict_do_nothing(
                    index_elements=["ticker", "fiscal_year", "fiscal_period", "metric_name"]
                )
            )
            result = await self.session.execute(stmt)
            inserted += result.rowcount or 0  # type: ignore[attr-defined]
        return inserted


class FreshnessRepository(DomainRepository[DataFreshness]):
    """Persistence for data freshness records."""

    model = DataFreshness

    def to_dto(self, obj: DataFreshness) -> FreshnessEntry:
        return FreshnessEntry.from_model(obj)

    async def get_for_ticker_type(self, ticker: str, data_type: str) -> DataFreshness | None:
        stmt = select(DataFreshness).where(
            DataFreshness.ticker == ticker.upper(),
            DataFreshness.data_type == data_type,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def upsert(
        self,
        ticker: str,
        data_type: str,
        record_count: int | None = None,
        status: str = "ok",
        error_message: str | None = None,
    ) -> DataFreshness:
        """Insert or update a freshness record; returns the ORM object."""
        now = datetime.now(UTC)
        ticker_upper = ticker.upper()
        stmt = pg_insert(DataFreshness).values(
            ticker=ticker_upper,
            data_type=data_type,
            checked_at=now,
            record_count=record_count,
            status=status,
            error_message=error_message,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["ticker", "data_type"],
            set_={
                "checked_at": stmt.excluded.checked_at,
                "record_count": stmt.excluded.record_count,
                "status": stmt.excluded.status,
                "error_message": stmt.excluded.error_message,
                "updated_at": func.now(),
            },
        ).returning(DataFreshness)
        stmt = stmt.execution_options(populate_existing=True)
        result = await self.session.execute(stmt)
        return result.scalar_one()

    async def list_all(
        self,
        ticker: str | None = None,
        data_type: str | None = None,
        status: str | None = None,
        limit: int | None = 100,
    ) -> list[DataFreshness]:
        stmt = select(DataFreshness).order_by(DataFreshness.checked_at.desc())
        if ticker:
            stmt = stmt.where(DataFreshness.ticker == ticker.upper())
        if data_type:
            stmt = stmt.where(DataFreshness.data_type == data_type)
        if status:
            stmt = stmt.where(DataFreshness.status == status)
        if limit is not None:
            stmt = stmt.limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def stats(self) -> list[tuple[str, int, datetime | None, datetime | None]]:
        """Aggregate stats grouped by data_type: (type, count, newest, oldest)."""
        result = await self.session.execute(
            select(
                DataFreshness.data_type,
                func.count(DataFreshness.id).label("count"),
                func.max(DataFreshness.checked_at).label("newest"),
                func.min(DataFreshness.checked_at).label("oldest"),
            ).group_by(DataFreshness.data_type)
        )
        return [(row[0], row[1], row[2], row[3]) for row in result.all()]
