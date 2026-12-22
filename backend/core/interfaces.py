"""Abstract interfaces (Protocols) for all external adapters.

Core layer defines *what* — implementations live in infrastructure/ or
each module's adapter sub-package.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from market.domain import FinancialMetricEntry

# ──  Market sub-services  ──────────────────────────────────────────────


@runtime_checkable
class PriceService(Protocol):
    """Interface for stock price queries and ingestion."""

    async def get_prices(
        self,
        ticker: str,
        start_date: Any | None = None,
        end_date: Any | None = None,
        limit: int = 100,
    ) -> list[Any]: ...

    async def fetch_and_store_prices(
        self, ticker: str, provider: str = "akshare"
    ) -> tuple[int, list[str]]: ...

    async def upsert_prices(self, ticker: str, prices: list[dict]) -> int: ...


@runtime_checkable
class FinancialService(Protocol):
    """Interface for financial metrics queries and ingestion."""

    async def get_financials(
        self,
        ticker: str,
        metric: str | None = None,
        fiscal_year: int | None = None,
    ) -> list[FinancialMetricEntry]: ...

    async def upsert_financials(self, ticker: str, metrics: list[FinancialMetricEntry]) -> int: ...


@runtime_checkable
class SearchService(Protocol):
    """Interface for stock search and symbol listing."""

    async def search_stocks(self, query: str, limit: int = 20) -> list[dict]: ...

    async def list_available_symbols(self, limit: int = 100) -> list[dict]: ...


@runtime_checkable
class ScreenerService(Protocol):
    """Interface for deterministic stock screener orchestration."""

    async def trigger_run(self, params: dict) -> Any:
        """手动触发一次筛选（presets 模式）；已有进行中运行时返回 None。"""
        ...
