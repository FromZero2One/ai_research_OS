"""Tests for pipeline.market_sync — the daily full-market A-share snapshot job."""

from __future__ import annotations

import datetime as dt
import faulthandler
import types
from pathlib import Path

import pytest
from sqlalchemy import select

import pipeline.market_sync as ms
from market.models import DataFreshness, IngestRun, StockPrice, StockSnapshot
from pipeline.market_sync import market_data_update

# The snapshot fetch + index-date fetch hit Sina over HTTP — never in tests.
pytestmark = pytest.mark.asyncio


def _bar(ticker: str, date: dt.date, close: float = 10.0) -> dict:
    return {
        "ticker": ticker,
        "date": date,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "volume": 1000,
        "adjusted_close": None,
    }


async def _seed(session, bars: list[dict]) -> None:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    stmt = pg_insert(StockPrice).values(bars)
    await session.execute(stmt)
    await session.commit()


async def _seed_stale_normal_bars(session) -> dt.date:
    """Seed a normal past bar for an A-share ticker; return that date."""
    d = dt.date(2026, 11, 27)
    await _seed(session, [_bar("600519", d)])
    return d


class _FakeResponse:
    def __init__(self, text: str):
        self.text = text
        self.status_code = 200

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        import json

        return json.loads(self.text)


class _FakeClient:
    """Stands in for httpx.AsyncClient inside market_data_update."""

    def __init__(self, index_text: str, snapshot_row: str | None = None):
        self._index_text = index_text
        self._snapshot_row = snapshot_row or (
            '{"code":"600519","name":"贵州茅台","open":10.0,"high":11.0,"low":9.5,"trade":10.8,'
            '"volume":1000,"turnoverratio":0.5,"nmc":10000,"mktcap":20000}'
        )
        self.snapshot_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None):
        if "getHQNodeData" in url:
            self.snapshot_calls += 1
            page = (params or {}).get("page", 1)
            # page 1 carries one row; later pages are empty so the
            # pagination loop in _fetch_snapshot terminates.
            body = f"[{self._snapshot_row}]" if page == 1 else "[]"
            return _FakeResponse(body)
        return _FakeResponse(self._index_text)


async def _run_update(
    monkeypatch, target_date: str | None, test_session, min_rows: int = 1
) -> tuple[dict, _FakeClient]:
    import contextlib

    fake = _FakeClient(f"{'x' * 10} 2026-11-30 {'y' * 10}")
    # Patch the httpx name inside pipeline.market_sync's namespace (not the
    # global httpx module) so no real HTTP can ever be attempted.
    monkeypatch.setattr(ms, "httpx", types.SimpleNamespace(AsyncClient=lambda **kwargs: fake))
    # 测试快照只有 1 行，默认最小行数阈值（生产 ~5000 只）放开到 1
    monkeypatch.setattr(ms, "_MIN_SNAPSHOT_ROWS", min_rows)

    async def _fake_latest(client):
        return dt.date.fromisoformat(target_date) if target_date else None

    monkeypatch.setattr(ms, "_latest_trading_date", _fake_latest)

    # market_data_update opens its own sessions via managed_session(); bind
    # those to the test session (NullPool engine, test DB) instead of the
    # production factory, which deadlocks under pytest-asyncio's Proactor
    # loop on Windows.
    @contextlib.asynccontextmanager
    async def _test_managed_session():
        yield test_session
        await test_session.commit()

    monkeypatch.setattr(ms, "managed_session", _test_managed_session)

    faulthandler.dump_traceback_later(20, exit=True)
    try:
        result = await market_data_update()
    finally:
        faulthandler.cancel_dump_traceback_later()
    return result, fake


async def test_future_dirty_bar_on_non_a_share_does_not_skip(test_session, monkeypatch):
    """A non-A-share ticker (e.g. legacy US data) holding a future-dated bar
    must NOT make the job believe the market is already up to date."""
    await _seed_stale_normal_bars(test_session)
    # the poison: a future-dated bar on a non-A-share ticker
    await _seed(test_session, [_bar("TESTUS", dt.date(2099, 1, 1))])

    result, fake = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok", f"job skipped: {result}"
    assert fake.snapshot_calls >= 1


@pytest.mark.parametrize("poison_ticker", ["200001", "900901", "430139", "830799"])
async def test_future_dirty_bar_on_b_share_neeq_bse_does_not_skip(
    test_session, monkeypatch, poison_ticker
):
    """B 股 / 北交所 / 新三板等非 A 股前缀不算 A 股最新交易日。"""
    await _seed_stale_normal_bars(test_session)
    await _seed(test_session, [_bar(poison_ticker, dt.date(2099, 1, 1))])

    result, fake = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok", f"job skipped: {result}"
    assert fake.snapshot_calls >= 1


async def test_future_dirty_bar_on_an_a_share_does_not_skip(test_session, monkeypatch):
    """The real historical failure path: dirty future-dated bars ingested for
    an ordinary A-share ticker (e.g. 2099 rows from an external source) must
    not suppress the daily update for the rest of the market."""
    await _seed_stale_normal_bars(test_session)
    await _seed(test_session, [_bar("000001", dt.date(2099, 12, 31))])

    result, fake = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok", f"job skipped: {result}"
    assert fake.snapshot_calls >= 1


async def test_bulk_upsert_chunks_large_snapshot(test_session):
    """全市场快照（>3276 行 × 10 参数）必须分批 upsert，避免超出 asyncpg 32767 参数上限。"""
    target = dt.date(2026, 11, 30)
    payload = [
        {
            "ticker": f"{600000 + i:06d}",
            "date": target,
            "open": 10.0,
            "high": 11.0,
            "low": 9.5,
            "close": 10.5,
            "volume": 1000.0,
            "adjusted_close": None,
            "outstanding_share": 1_000_000.0,
        }
        for i in range(4000)
    ]
    written = await ms._upsert_price_batches(test_session, payload)
    await test_session.commit()
    assert written == 4000
    count = (
        (await test_session.execute(select(StockPrice).where(StockPrice.date == target)))
        .scalars()
        .all()
    )
    assert len(count) == 4000

    # 同日重跑幂等（不产生重复行，更新字段）
    payload[0]["close"] = 10.8
    await ms._upsert_price_batches(test_session, payload)
    await test_session.commit()
    test_session.expire_all()
    row_count = len(
        (await test_session.execute(select(StockPrice.id).where(StockPrice.date == target))).all()
    )
    assert row_count == 4000
    updated_close = (
        await test_session.execute(
            select(StockPrice.close).where(StockPrice.date == target, StockPrice.ticker == "600000")
        )
    ).scalar_one()
    assert updated_close == 10.8


async def test_idempotent_same_day_rerun(test_session, monkeypatch):
    """同日重跑不产生重复行；target==latest 时重新抓快照并 upsert 纠错。"""
    await _seed_stale_normal_bars(test_session)

    result1, _ = await _run_update(monkeypatch, "2026-11-30", test_session)
    assert result1["status"] == "ok"

    count = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.date == dt.date(2026, 11, 30))
            )
        )
        .scalars()
        .all()
    )
    assert len(count) >= 1
    first_run_rows = len(count)

    result2, _ = await _run_update(monkeypatch, "2026-11-30", test_session)
    assert result2["status"] == "ok", f"same-day rerun unexpected: {result2}"

    count2 = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.date == dt.date(2026, 11, 30))
            )
        )
        .scalars()
        .all()
    )
    assert len(count2) == first_run_rows


async def test_backfill_extrapolates_from_last_known_ratio(test_session):
    """非除权日：沿用该票最近一个已知复权比值（adjusted_close / close）补齐当日。"""
    d1, d2 = dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    await _seed(
        test_session,
        [
            {**_bar("600519", d1, close=10.0), "adjusted_close": 30.0},
            {**_bar("600519", d2, close=10.8)},  # 日更快照写入：复权列为空
        ],
    )

    filled = await ms._backfill_adjusted_close(test_session, d2)

    assert filled == 1
    row = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.ticker == "600519", StockPrice.date == d2)
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close == pytest.approx(32.4)


async def test_backfill_allows_main_board_limit_up(test_session):
    """主板涨停正好 +10%，是日常波动不是除权，必须照补（曾被 0.10 阈值误判）。"""
    d1, d2 = dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    await _seed(
        test_session,
        [
            {**_bar("600519", d1, close=10.0), "adjusted_close": 30.0},
            {**_bar("600519", d2, close=11.0)},
        ],
    )

    filled = await ms._backfill_adjusted_close(test_session, d2)

    assert filled == 1


async def test_backfill_skips_suspected_ex_event(test_session):
    """单日涨跌超过阈值 → 视为疑似除权，因子不可猜，留 NULL 等下游按停牌处理。"""
    d1, d2 = dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    await _seed(
        test_session,
        [
            {**_bar("600519", d1, close=10.0), "adjusted_close": 30.0},
            {**_bar("600519", d2, close=5.0)},  # 缩股级别跳变
        ],
    )

    filled = await ms._backfill_adjusted_close(test_session, d2)

    assert filled == 0
    row = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.ticker == "600519", StockPrice.date == d2)
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close is None


async def test_backfill_uses_nearest_known_bar_not_yesterday(test_session):
    """外推基准是「最近一个有复权值的那天」，中间空档不阻断后续补齐。"""
    d1, d2, d3 = dt.date(2026, 11, 26), dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    await _seed(
        test_session,
        [
            {**_bar("600519", d1, close=10.0), "adjusted_close": 30.0},
            {**_bar("600519", d2, close=20.0)},  # 当天被判疑似除权，留空
            {**_bar("600519", d3, close=10.5)},
        ],
    )

    filled = await ms._backfill_adjusted_close(test_session, d3)

    assert filled == 1
    row = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.ticker == "600519", StockPrice.date == d3)
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close == pytest.approx(31.5)


async def test_backfill_leaves_new_listing_without_history_null(test_session):
    """库里没有历史复权值的新票不猜，保持 NULL。"""
    d = dt.date(2026, 11, 30)
    await _seed(test_session, [_bar("600999", d, close=12.0)])

    filled = await ms._backfill_adjusted_close(test_session, d)

    assert filled == 0
    row = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.ticker == "600999", StockPrice.date == d)
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close is None


async def test_daily_update_backfills_written_bars(test_session, monkeypatch):
    """整轮日更跑完，当日快照行应带上复权值（右端口径不能继续裸着）。"""
    d1 = dt.date(2026, 11, 27)
    await _seed(test_session, [{**_bar("600519", d1, close=10.0), "adjusted_close": 30.0}])

    result, _ = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok", f"job skipped: {result}"
    assert result["adjusted_filled"] >= 1
    row = (
        (
            await test_session.execute(
                select(StockPrice).where(
                    StockPrice.ticker == "600519", StockPrice.date == dt.date(2026, 11, 30)
                )
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close == pytest.approx(30.0 * row.close / 10.0)


async def test_backfill_uses_settlement_on_ex_dividend_day(test_session):
    """除息日：settlement 是除权参考价 → adjusted = close × prev_adj / settlement。"""
    d1, d2 = dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    await _seed(
        test_session,
        [
            {**_bar("600519", d1, close=10.0), "adjusted_close": 30.0},
            {**_bar("600519", d2, close=9.5)},
        ],
    )

    filled = await ms._backfill_adjusted_close(test_session, d2, {"600519": 9.0})

    assert filled == 1
    row = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.ticker == "600519", StockPrice.date == d2)
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close == pytest.approx(round(9.5 * 30.0 / 9.0, 6))


async def test_backfill_ignores_settlement_rounding_noise(test_session):
    """非除权日 settlement 与昨收差 0.3%（三位小数舍入）→ 仍按比值外推，不引入漂移。"""
    d1, d2 = dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    await _seed(
        test_session,
        [
            {**_bar("600519", d1, close=10.0), "adjusted_close": 30.0},
            {**_bar("600519", d2, close=9.5)},
        ],
    )

    await ms._backfill_adjusted_close(test_session, d2, {"600519": 9.97})

    row = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.ticker == "600519", StockPrice.date == d2)
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close == pytest.approx(28.5)  # 9.5 × 30/10


async def test_backfill_settlement_missing_falls_back_to_ratio(test_session):
    """settlement 缺失 → 回退既有比值外推（行为与改前一致）。"""
    d1, d2 = dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    await _seed(
        test_session,
        [
            {**_bar("600519", d1, close=10.0), "adjusted_close": 30.0},
            {**_bar("600519", d2, close=9.5)},
        ],
    )

    await ms._backfill_adjusted_close(test_session, d2, {"600519": None})

    row = (
        (
            await test_session.execute(
                select(StockPrice).where(StockPrice.ticker == "600519", StockPrice.date == d2)
            )
        )
        .scalars()
        .one()
    )
    assert row.adjusted_close == pytest.approx(28.5)


async def test_fetch_snapshot_derives_outstanding_share_from_nmc():
    """日更快照：流通股本 = 流通市值 nmc(万元) × 1e4 / 现价。"""

    class _Client:
        async def get(self, url, params=None):
            page = (params or {}).get("page", 1)
            body = (
                '[{"code":"600519","open":10.0,"high":11.0,"low":9.5,"trade":10.8,'
                '"volume":1000,"nmc":13500,"mktcap":13560}]'
                if page == 1
                else "[]"
            )
            return _FakeResponse(body)

    rows = await ms._fetch_snapshot(_Client())

    assert rows[0]["ticker"] == "600519"
    assert rows[0]["outstanding_share"] == pytest.approx(13500 * 1e4 / 10.8)


async def test_fetch_snapshot_parses_snapshot_fields_and_units():
    """快照扩展字段：name / turnover=turnoverratio / 市值万元×1e4 → 元。"""

    class _Client:
        async def get(self, url, params=None):
            page = (params or {}).get("page", 1)
            body = (
                '[{"code":"600519","name":" 贵州茅台 ","open":"10.0","high":"11.0",'
                '"low":"9.5","trade":"10.8","volume":"1000","turnoverratio":"0.53",'
                '"nmc":13500,"mktcap":13560}]'
                if page == 1
                else "[]"
            )
            return _FakeResponse(body)

    rows = await ms._fetch_snapshot(_Client())

    row = rows[0]
    assert row["name"] == "贵州茅台"
    assert row["turnover"] == pytest.approx(0.53)
    assert row["market_cap"] == pytest.approx(13560 * 1e4)
    assert row["float_market_cap"] == pytest.approx(13500 * 1e4)


async def _market_freshness(session) -> DataFreshness | None:
    return (
        await session.execute(
            select(DataFreshness).where(
                DataFreshness.ticker == "__MARKET__",
                DataFreshness.data_type == "prices",
            )
        )
    ).scalar_one_or_none()


async def test_ok_update_writes_market_freshness(test_session, monkeypatch):
    """日更成功写市场级 freshness：ticker=__MARKET__ / prices，ok + record_count。"""
    await _seed_stale_normal_bars(test_session)

    result, _ = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok"
    row = await _market_freshness(test_session)
    assert row is not None
    assert row.status == "ok"
    assert row.record_count == result["rows"]
    assert row.error_message is None


async def test_up_to_date_writes_freshness_ok(test_session, monkeypatch):
    """目标日早于本地最新交易日（target < latest）：已覆盖，记 ok + 0 行。"""
    await _seed(test_session, [_bar("600519", dt.date(2026, 12, 1))])

    result, _ = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "up_to_date"
    row = await _market_freshness(test_session)
    assert row is not None
    assert row.status == "ok"
    assert row.record_count == 0


async def test_empty_snapshot_records_freshness_error(test_session, monkeypatch):
    await _seed_stale_normal_bars(test_session)

    async def _empty(client):
        return []

    monkeypatch.setattr(ms, "_fetch_snapshot", _empty)

    result, _ = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "skipped"
    assert result["reason"] == "empty_snapshot"
    row = await _market_freshness(test_session)
    assert row is not None
    assert row.status == "error"
    assert "empty_snapshot" in (row.error_message or "")


async def test_no_trading_date_records_freshness_error(test_session, monkeypatch):
    await _seed_stale_normal_bars(test_session)

    result, _ = await _run_update(monkeypatch, None, test_session)

    assert result == {"status": "skipped", "reason": "no_trading_date"}
    row = await _market_freshness(test_session)
    assert row is not None
    assert row.status == "error"
    assert "no_trading_date" in (row.error_message or "")


async def test_fetch_failure_records_freshness_error_and_raises(test_session, monkeypatch):
    """采集异常：先落 freshness error，再把异常抛给调度审计。"""
    await _seed_stale_normal_bars(test_session)

    async def _boom(client):
        raise RuntimeError("sina down")

    monkeypatch.setattr(ms, "_fetch_snapshot", _boom)

    with pytest.raises(RuntimeError, match="sina down"):
        await _run_update(monkeypatch, "2026-11-30", test_session)

    row = await _market_freshness(test_session)
    assert row is not None
    assert row.status == "error"
    assert "sina down" in (row.error_message or "")


async def test_fetch_snapshot_parses_string_numeric_fields():
    """新浪快照 OHLCV 可能是字符串/'-'：统一 _as_float，非法收盘跳过。"""

    class _Client:
        async def get(self, url, params=None):
            page = (params or {}).get("page", 1)
            body = (
                '[{"code":"600519","open":"10.0","high":"11.0","low":"9.5",'
                '"trade":"10.8","volume":"1000","settlement":"-"},'
                '{"code":"000001","open":"-","high":"-","low":"-",'
                '"trade":"-","volume":"-"},'
                '{"code":"300750","trade":"0","volume":"1"}]'
                if page == 1
                else "[]"
            )
            return _FakeResponse(body)

    rows = await ms._fetch_snapshot(_Client())

    assert len(rows) == 1
    row = rows[0]
    assert row["ticker"] == "600519"
    assert row["open"] == pytest.approx(10.0)
    assert row["high"] == pytest.approx(11.0)
    assert row["low"] == pytest.approx(9.5)
    assert row["close"] == pytest.approx(10.8)
    assert row["volume"] == pytest.approx(1000.0)
    assert row["_settlement"] is None


async def test_latest_trading_date_raises_on_http_error():
    class _Resp:
        status_code = 503
        text = "2026-11-30"

        def raise_for_status(self):
            raise RuntimeError("HTTP 503")

    class _Client:
        async def get(self, url):
            return _Resp()

    with pytest.raises(RuntimeError, match="503"):
        await ms._latest_trading_date(_Client())


async def test_snapshot_http_error_raises_after_retries(monkeypatch):
    class _Resp:
        status_code = 500
        text = "[]"

        def raise_for_status(self):
            raise RuntimeError("HTTP 500")

    class _Client:
        async def get(self, url, params=None):
            return _Resp()

    async def _no_sleep(_):
        return None

    monkeypatch.setattr("asyncio.sleep", _no_sleep)
    with pytest.raises(RuntimeError, match="failed after retries"):
        await ms._fetch_snapshot(_Client())


async def test_incomplete_snapshot_skipped(test_session, monkeypatch):
    """快照行数低于最小阈值 → 视为不完整，跳过并记 freshness error。"""
    await _seed_stale_normal_bars(test_session)

    result, _ = await _run_update(monkeypatch, "2026-11-30", test_session, min_rows=5)

    assert result["status"] == "skipped"
    assert result["reason"] == "incomplete_snapshot"
    row = await _market_freshness(test_session)
    assert row is not None
    assert row.status == "error"
    assert "incomplete_snapshot" in (row.error_message or "")


async def test_contract_rejected_snapshot_not_published(test_session, monkeypatch):
    """契约拒绝（关键字段覆盖率过低）：不写价表/快照表，记 rejected 与 freshness error。"""
    await _seed_stale_normal_bars(test_session)

    async def _bad_rows(client):
        return [{"ticker": "600519", "close": 10.8}]

    monkeypatch.setattr(ms, "_fetch_snapshot", _bad_rows)

    result, _ = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "skipped"
    assert result["reason"] == "contract_rejected"
    target = dt.date(2026, 11, 30)
    prices = (
        (await test_session.execute(select(StockPrice).where(StockPrice.date == target)))
        .scalars()
        .all()
    )
    assert prices == []
    snaps = (
        (
            await test_session.execute(
                select(StockSnapshot).where(StockSnapshot.trade_date == target)
            )
        )
        .scalars()
        .all()
    )
    assert snaps == []
    fresh = await _market_freshness(test_session)
    assert fresh is not None
    assert fresh.status == "error"
    assert "contract_rejected" in (fresh.error_message or "")
    assert "覆盖率过低" in (fresh.error_message or "")
    runs = (
        (
            await test_session.execute(
                select(IngestRun).where(IngestRun.dataset == "market_snapshot")
            )
        )
        .scalars()
        .all()
    )
    assert len(runs) == 1
    assert runs[0].status == "rejected"
    assert "覆盖率过低" in (runs[0].error_message or "")
    assert runs[0].file_path is not None
    assert Path(runs[0].file_path).is_file()


async def test_ok_update_writes_snapshot_and_ingest_run(test_session, monkeypatch):
    """日更成功：同一事务写 stock_snapshot，并记 ingest_runs(ok) + 原始文件。"""
    await _seed_stale_normal_bars(test_session)

    result, _ = await _run_update(monkeypatch, "2026-11-30", test_session)

    assert result["status"] == "ok"
    target = dt.date(2026, 11, 30)
    snaps = (
        (
            await test_session.execute(
                select(StockSnapshot).where(StockSnapshot.trade_date == target)
            )
        )
        .scalars()
        .all()
    )
    assert len(snaps) == 1
    snap = snaps[0]
    assert snap.ticker == "600519"
    assert snap.name == "贵州茅台"
    assert snap.price == pytest.approx(10.8)
    assert snap.turnover == pytest.approx(0.5)
    assert snap.market_cap == pytest.approx(20000 * 1e4)
    assert snap.float_market_cap == pytest.approx(10000 * 1e4)
    assert snap.source == "sina"

    runs = (
        (
            await test_session.execute(
                select(IngestRun).where(IngestRun.dataset == "market_snapshot")
            )
        )
        .scalars()
        .all()
    )
    assert len(runs) == 1
    run = runs[0]
    assert run.source == "sina"
    assert run.status == "ok"
    assert run.row_count == 1
    assert run.trade_date == target
    assert run.file_path is not None
    assert Path(run.file_path).is_file()
    assert run.content_hash is not None


async def test_same_day_rerun_corrects_existing_bar(test_session, monkeypatch):
    """同日重跑：旧行被更新纠正（DO UPDATE），adjusted_close 重新回填。"""
    from sqlalchemy import update as sa_update

    d1 = dt.date(2026, 11, 27)
    await _seed(test_session, [{**_bar("600519", d1, close=10.0), "adjusted_close": 30.0}])

    result1, _ = await _run_update(monkeypatch, "2026-11-30", test_session)
    assert result1["status"] == "ok"

    # 模拟同日入库的坏值（如旧口径写错）
    await test_session.execute(
        sa_update(StockPrice)
        .where(StockPrice.ticker == "600519", StockPrice.date == dt.date(2026, 11, 30))
        .values(close=99.0, volume=1.0, adjusted_close=123.0)
    )
    await test_session.commit()

    result2, _ = await _run_update(monkeypatch, "2026-11-30", test_session)
    assert result2["status"] == "ok"

    test_session.expire_all()
    row = (
        (
            await test_session.execute(
                select(StockPrice).where(
                    StockPrice.ticker == "600519", StockPrice.date == dt.date(2026, 11, 30)
                )
            )
        )
        .scalars()
        .one()
    )
    assert row.close == pytest.approx(10.8)
    assert row.volume == pytest.approx(1000.0)
    assert row.adjusted_close == pytest.approx(10.8 * 30.0 / 10.0)
