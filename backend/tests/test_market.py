"""Tests for Market Center — price, financials, search endpoints.

MySQL 镜像层已移除：全部走 PG 缓存 + akshare subprocess（测试环境无外网/无
akshare venv，因此采集路径断言空结果不报错即可）。
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient


class TestMarketData:
    def test_get_prices_empty_ticker(self, client: TestClient):
        """无缓存且无法采集时返回空列表而非报错。"""
        resp = client.get("/api/v1/market/prices/000000?limit=3")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert "prices" in data

    def test_get_prices_us_stock(self, client: TestClient):
        """US stock prices return empty from PG (no data ingested)."""
        resp = client.get("/api/v1/market/prices/AAPL?limit=3")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["prices"] == []

    def test_get_financials_no_data(self, client: TestClient):
        """无缓存且无 akshare venv 时返回空指标而非报错。"""
        resp = client.get("/api/v1/market/financials/000001?fiscal_year=2026")
        assert resp.status_code == 200, resp.text

    def test_search_no_match(self, client: TestClient):
        resp = client.get("/api/v1/market/search?query=不存在的公司xyz")
        assert resp.status_code == 200, resp.text
        assert resp.json()["count"] == 0

    def test_search_by_symbol(self, client: TestClient):
        """搜索命中 PG Companies 表（conftest 种子公司）。"""
        resp = client.get("/api/v1/market/search?query=AAPL")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        if data["count"] > 0:
            assert any(r["symbol"] == "AAPL" for r in data["results"])


class TestFreshnessOnError:
    """采集失败时 freshness 落 error 状态——数据质量看板能显出陈旧，
    不再只在日志里留一句 warning（失败被静默的问题）。"""

    @pytest.mark.asyncio
    async def test_price_fetch_failure_records_freshness_error(self, monkeypatch):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        from market.service import price_service as ps

        request_session = SimpleNamespace(name="request")
        fresh_session = SimpleNamespace(name="fresh")
        recorded: list[dict] = []

        @asynccontextmanager
        async def _fake_managed_session():
            yield fresh_session

        async def _fake_record(session, ticker, data_type, record_count=None, status="ok"):
            recorded.append(
                {"session": session, "ticker": ticker, "data_type": data_type, "status": status}
            )

        async def _fail_fetch(self, ticker):
            raise RuntimeError("akshare subprocess exploded")

        async def _no_cache(*a, **k):
            return []

        monkeypatch.setattr(ps, "managed_session", _fake_managed_session)
        monkeypatch.setattr(ps, "record_freshness", _fake_record)
        monkeypatch.setattr(ps.PriceService, "fetch_akshare", _fail_fetch)
        monkeypatch.setattr(ps.PriceService, "_get_prices_from_pg", _no_cache)

        svc = ps.PriceService(request_session)
        # 失败路径已移入后台补采协程（GET /prices 不再同步抓取）——直接调它
        await svc._background_refill("600519")
        assert len(recorded) == 1
        assert recorded[0]["session"] is fresh_session
        assert recorded[0]["status"] == "error"
        assert recorded[0]["ticker"] == "600519"
        assert recorded[0]["data_type"] == "prices"

    @pytest.mark.asyncio
    async def test_background_refill_persists_with_fresh_session(self, monkeypatch):
        """后台补采落库必须用独立 session，不能复用请求级 session。"""
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        from market.service import price_service as ps

        request_session = SimpleNamespace(name="request")
        fresh_session = SimpleNamespace(name="fresh")
        seen: list[dict] = []

        @asynccontextmanager
        async def _fake_managed_session():
            yield fresh_session

        async def _fake_fetch(self, ticker):
            return ([{"date": "2026-01-05", "close": 10.0}], [])

        async def _fake_upsert(self, ticker, prices):
            seen.append({"session": self.session, "ticker": ticker, "prices": prices})
            return 1

        monkeypatch.setattr(ps, "managed_session", _fake_managed_session)
        monkeypatch.setattr(ps.PriceService, "fetch_akshare", _fake_fetch)
        monkeypatch.setattr(ps.PriceService, "upsert_prices", _fake_upsert)

        ps._NEGATIVE_CACHE.pop("600519", None)
        svc = ps.PriceService(request_session)
        await svc._background_refill("600519")

        assert len(seen) == 1
        assert seen[0]["session"] is fresh_session
        assert seen[0]["ticker"] == "600519"
        assert "600519" not in ps._NEGATIVE_CACHE

    @pytest.mark.asyncio
    async def test_financial_fetch_failure_records_freshness_error(self, monkeypatch):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        from market.service import financial_service as fs

        request_session = SimpleNamespace(name="request")
        fresh_session = SimpleNamespace(name="fresh")
        recorded: list[dict] = []

        @asynccontextmanager
        async def _fake_managed_session():
            yield fresh_session

        async def _fake_record(session, ticker, data_type, record_count=None, status="ok"):
            recorded.append(
                {"session": session, "ticker": ticker, "data_type": data_type, "status": status}
            )

        async def _fail_fetch(self, ticker):
            raise RuntimeError("akshare down")

        async def _no_cache(*a, **k):
            return []

        monkeypatch.setattr(fs, "managed_session", _fake_managed_session)
        monkeypatch.setattr(fs, "record_freshness", _fake_record)
        monkeypatch.setattr(fs.FinancialService, "_fetch_akshare_financials", _fail_fetch)

        class _FakeBg:
            @staticmethod
            def spawn_bg(coro):
                coro.close()

        monkeypatch.setattr(fs, "_background", _FakeBg)
        fs._NEGATIVE_CACHE.pop("600519", None)

        svc = fs.FinancialService(request_session)
        svc.repo = SimpleNamespace(get_for_ticker=_no_cache)
        out = await svc.get_financials("600519")
        assert out == []
        # 失败路径已移入后台补采协程（GET /financials 不再同步抓取）——直接调它
        await svc._background_refill("600519")
        assert len(recorded) == 1
        assert recorded[0]["session"] is fresh_session
        assert recorded[0]["status"] == "error"
        assert recorded[0]["ticker"] == "600519"
        assert recorded[0]["data_type"] == "financials"

    @pytest.mark.asyncio
    async def test_financial_cache_miss_spawns_background_not_inline(self, monkeypatch):
        """财务缓存 miss 不再请求内同步起 akshare 子进程（最长 60s），改后台补采立即返回空。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from market.service import financial_service as fs

        spawned: list = []

        class _FakeBg:
            @staticmethod
            def spawn_bg(coro):
                spawned.append(coro)
                coro.close()

        monkeypatch.setattr(fs, "_background", _FakeBg)
        monkeypatch.setattr(
            fs.FinancialService, "_fetch_akshare_financials", AsyncMock(return_value=[])
        )
        fs._NEGATIVE_CACHE.clear()

        svc = fs.FinancialService(SimpleNamespace())
        svc.repo = SimpleNamespace(get_for_ticker=AsyncMock(return_value=[]))
        out = await svc.get_financials("600519")

        assert out == []
        assert len(spawned) == 1
        svc._fetch_akshare_financials.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_financial_negative_cache_blocks_background_spawn(self, monkeypatch):
        import time
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from market.service import financial_service as fs

        fs._NEGATIVE_CACHE["600520"] = time.time()
        spawned: list = []

        class _FakeBg:
            @staticmethod
            def spawn_bg(coro):
                spawned.append(coro)
                coro.close()

        monkeypatch.setattr(fs, "_background", _FakeBg)
        svc = fs.FinancialService(SimpleNamespace())
        svc.repo = SimpleNamespace(get_for_ticker=AsyncMock(return_value=[]))
        out = await svc.get_financials("600520")
        assert out == []
        assert spawned == []

    @pytest.mark.asyncio
    async def test_financial_background_refill_persists_with_fresh_session(self, monkeypatch):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        from market.service import financial_service as fs

        request_session = SimpleNamespace(name="request")
        fresh_session = SimpleNamespace(name="fresh")
        seen: list[dict] = []

        @asynccontextmanager
        async def _fake_managed_session():
            yield fresh_session

        async def _fake_fetch(self, ticker):
            return [SimpleNamespace(metric_name="roe")]

        async def _fake_upsert(self, ticker, metrics):
            seen.append({"session": self.session, "ticker": ticker, "metrics": metrics})
            return 1

        monkeypatch.setattr(fs, "managed_session", _fake_managed_session)
        monkeypatch.setattr(fs.FinancialService, "_fetch_akshare_financials", _fake_fetch)
        monkeypatch.setattr(fs.FinancialService, "upsert_financials", _fake_upsert)
        fs._NEGATIVE_CACHE.pop("600519", None)

        svc = fs.FinancialService(request_session)
        await svc._background_refill("600519")

        assert len(seen) == 1
        assert seen[0]["session"] is fresh_session
        assert seen[0]["ticker"] == "600519"
        assert "600519" not in fs._NEGATIVE_CACHE

    def test_akshare_executor_logs_exception(self, monkeypatch):
        """akshare_executor 的裸 except 必须留下日志——否则子进程层
        失败时连一行线索都没有。（structlog 直写 stdout，用 spy 断言）"""
        from market import akshare_executor as ae

        warned: list[str] = []
        monkeypatch.setattr(
            ae,
            "logger",
            type(
                "_Spy",
                (),
                {"warning": staticmethod(lambda m, *a: warned.append(str(m % a) if a else str(m)))},
            )(),
        )

        def _boom(*a, **k):
            raise OSError("uv not found")

        monkeypatch.setattr(ae._sp, "run", _boom)
        out = ae.run_akshare("print(1)")
        assert out is None
        assert any("uv not found" in w for w in warned)


class TestNegativeCache:
    """GET /prices 缓存 miss → 后台补采不阻塞请求；无数据票 24h 负缓存
    防止前端一张图表页对几十只票各起一个 akshare 子进程。"""

    @pytest.fixture(autouse=True)
    def _clean_negative_cache(self):
        from market.service import price_service as ps

        ps._NEGATIVE_CACHE.clear()
        yield
        ps._NEGATIVE_CACHE.clear()

    @pytest.mark.asyncio
    async def test_cache_miss_spawns_background_not_inline(self, monkeypatch):
        from types import SimpleNamespace

        from market.service import price_service as ps

        spawned: list = []

        class _FakeBg:
            @staticmethod
            def spawn_bg(coro):
                spawned.append(coro)
                coro.close()  # 不真正执行，防测试外泄 IO

        monkeypatch.setattr(ps, "_background", _FakeBg)
        monkeypatch.setattr(ps.PriceService, "_get_prices_from_pg", AsyncMock(return_value=[]))

        svc = ps.PriceService(SimpleNamespace())
        fetch_spy = AsyncMock(return_value=([], []))
        monkeypatch.setattr(svc, "fetch_akshare", fetch_spy)

        out = await svc.get_prices("600519")
        assert out == []
        fetch_spy.assert_not_awaited()  # 请求内不再同步抓取
        assert len(spawned) == 1  # 而是起了后台协程

    @pytest.mark.asyncio
    async def test_negative_cache_blocks_subsequent_fetch(self, monkeypatch):
        from types import SimpleNamespace

        from market.service import price_service as ps

        # 预置负缓存
        ps._NEGATIVE_CACHE["600520"] = __import__("time").time()

        spawned: list = []

        class _FakeBg:
            @staticmethod
            def spawn_bg(coro):
                spawned.append(coro)
                coro.close()

        monkeypatch.setattr(ps, "_background", _FakeBg)
        monkeypatch.setattr(ps.PriceService, "_get_prices_from_pg", AsyncMock(return_value=[]))

        svc = ps.PriceService(SimpleNamespace())
        fetch_spy = AsyncMock(return_value=([], []))
        monkeypatch.setattr(svc, "fetch_akshare", fetch_spy)

        out = await svc.get_prices("600520")
        assert out == []
        assert spawned == []  # 负缓存期内连后台协程都不起
        fetch_spy.assert_not_awaited()

    def test_negative_cache_expiry(self):
        """过期条目自动清除，不永久累积。"""
        import time

        from market.service import price_service as ps

        ps._NEGATIVE_CACHE.clear()
        ps._NEGATIVE_CACHE["OLD"] = time.time() - 25 * 3600
        assert ps._is_negatively_cached("OLD") is False
        assert "OLD" not in ps._NEGATIVE_CACHE  # 过期即清理
        ps._NEGATIVE_CACHE["NEW"] = time.time()
        assert ps._is_negatively_cached("NEW") is True


class TestFreshnessService:
    """新鲜度看板：health/status 口径统一、不截断、空集 all_fresh=False。"""

    @staticmethod
    def _row(ticker: str, checked_at, status: str = "ok", data_type: str = "prices"):
        from market.models import DataFreshness

        return DataFreshness(
            ticker=ticker,
            data_type=data_type,
            checked_at=checked_at,
            record_count=1,
            status=status,
            error_message="boom" if status == "error" else None,
        )

    async def test_status_filter_uses_health_not_db_status(self, test_session):
        from datetime import UTC, datetime, timedelta

        from market.service.freshness_service import FreshnessService

        now = datetime.now(UTC)
        test_session.add_all(
            [
                self._row("AAA", now, status="ok"),  # health=ok
                self._row("BBB", now - timedelta(hours=48), status="ok"),  # health=stale
                self._row("CCC", now, status="error"),  # health=error（即使刚拉过）
                self._row("DDD", now - timedelta(hours=21), status="ok"),  # health=warn
            ]
        )
        await test_session.flush()
        svc = FreshnessService(test_session)

        stale = await svc.get_freshness(status="stale")
        assert [r["ticker"] for r in stale] == ["BBB"]
        assert stale[0]["health"] == "stale"

        error = await svc.get_freshness(status="error")
        assert [r["ticker"] for r in error] == ["CCC"]
        assert error[0]["health"] == "error"

        warn = await svc.get_freshness(status="warn")
        assert [r["ticker"] for r in warn] == ["DDD"]

        ok = await svc.get_freshness(status="ok")
        assert [r["ticker"] for r in ok] == ["AAA"]

        # 过滤在 health 上做，limit 在过滤后生效
        limited = await svc.get_freshness(status="stale", limit=1)
        assert len(limited) == 1

    async def test_dashboard_and_stale_not_truncated(self, test_session):
        from datetime import UTC, datetime, timedelta

        from market.service.freshness_service import FreshnessService

        now = datetime.now(UTC)
        old = now - timedelta(hours=72)
        rows = [self._row(f"{i:06d}", old) for i in range(1050)]
        rows += [self._row(f"9{i:05d}", now) for i in range(50)]
        test_session.add_all(rows)
        await test_session.flush()
        svc = FreshnessService(test_session)

        all_rows = await svc.get_freshness(limit=None)
        assert len(all_rows) == 1100

        dashboard = await svc.get_quality_dashboard()
        assert dashboard["counts"]["total_records"] == 1100
        assert dashboard["counts"]["total_tickers"] == 1100
        assert dashboard["counts"]["stale"] == 1050
        assert dashboard["source_coverage_ratio"]["prices"] == 1.0

        stale = await svc.get_stale_tickers()
        assert len(stale) == 1050

    async def test_empty_ticker_summary_all_fresh_false(self, test_session):
        from market.service.freshness_service import FreshnessService

        summary = await FreshnessService(test_session).get_ticker_summary("600519")
        assert summary["data_types"] == {}
        assert summary["all_fresh"] is False
