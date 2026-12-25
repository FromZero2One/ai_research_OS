"""数据源适配器接缝单测（fast）：SourcePayload / sina 适配器 / fetch_with_fallback。"""

from __future__ import annotations

import dataclasses
import datetime as dt

import pytest

from market.sources import SOURCE_PRIORITY, SourcePayload, fetch_with_fallback
from market.sources.sina import (
    SinaSnapshotAdapter,
    build_snapshot_payload,
    fetch_snapshot_payload,
)

pytestmark = pytest.mark.fast

DAY = dt.date(2026, 12, 16)
TS = dt.datetime(2026, 12, 16, 10, 0, 0, tzinfo=dt.UTC)


def _payload(source: str = "sina", rows: list[dict] | None = None) -> SourcePayload:
    return SourcePayload(
        source=source,
        dataset="market_snapshot",
        trade_date=DAY,
        rows=rows if rows is not None else [{"ticker": "600519"}],
        fetched_at=TS,
    )


def test_source_payload_fields_and_frozen():
    p = _payload()
    assert p.source == "sina"
    assert p.dataset == "market_snapshot"
    assert p.trade_date == DAY
    assert p.rows == [{"ticker": "600519"}]
    assert p.fetched_at == TS
    assert p.meta == {}
    with pytest.raises(dataclasses.FrozenInstanceError):
        p.source = "other"  # type: ignore[misc]


def test_build_snapshot_payload_meta_and_defaults():
    p = build_snapshot_payload(
        [{"ticker": "600519"}], trade_date=DAY, fetched_at=TS, meta={"pages": 68}
    )
    assert p.source == "sina"
    assert p.dataset == "market_snapshot"
    assert p.trade_date == DAY
    assert p.fetched_at == TS
    assert p.meta == {"pages": 68}

    default_ts = build_snapshot_payload([], trade_date=DAY)
    assert default_ts.fetched_at.tzinfo is not None
    assert default_ts.rows == []


async def test_fetch_snapshot_payload_uses_injected_fetcher():
    called = 0

    async def _fetcher():
        nonlocal called
        called += 1
        return [{"ticker": "600519", "close": 10.0}]

    p = await fetch_snapshot_payload(_fetcher, trade_date=DAY)

    assert called == 1
    assert p.source == "sina"
    assert p.dataset == "market_snapshot"
    assert p.trade_date == DAY
    assert p.rows == [{"ticker": "600519", "close": 10.0}]


async def test_sina_adapter_returns_payload_and_rejects_bad_dataset():
    async def _fetcher():
        return [{"ticker": "600519"}]

    adapter = SinaSnapshotAdapter(_fetcher)
    assert adapter.source == "sina"
    p = await adapter.fetch("market_snapshot", trade_date=DAY)
    assert p.rows == [{"ticker": "600519"}]
    assert p.trade_date == DAY

    with pytest.raises(ValueError, match="不支持数据集"):
        await adapter.fetch("yjbb", trade_date=DAY)


async def test_registry_priority_first_source_success():
    calls: list[str] = []

    async def _first():
        calls.append("first")
        return _payload("first")

    async def _second():
        calls.append("second")
        return _payload("second")

    payload, errors = await fetch_with_fallback(
        "demo", {"first": _first, "second": _second}, priority=("first", "second")
    )

    assert payload is not None
    assert payload.source == "first"
    assert errors == []
    assert calls == ["first"]


async def test_registry_falls_back_to_second_source_with_error_list():
    calls: list[str] = []

    async def _first():
        calls.append("first")
        raise RuntimeError("primary down")

    async def _second():
        calls.append("second")
        return _payload("second")

    payload, errors = await fetch_with_fallback(
        "demo", {"first": _first, "second": _second}, priority=("first", "second")
    )

    assert payload is not None
    assert payload.source == "second"
    assert calls == ["first", "second"]
    assert len(errors) == 1
    assert "first" in errors[0]
    assert "primary down" in errors[0]


async def test_registry_all_sources_fail_returns_none_and_errors():
    async def _first():
        raise RuntimeError("down A")

    async def _second():
        raise RuntimeError("down B")

    payload, errors = await fetch_with_fallback(
        "demo", {"first": _first, "second": _second}, priority=("first", "second")
    )

    assert payload is None
    assert len(errors) == 2
    assert any("down A" in e for e in errors)
    assert any("down B" in e for e in errors)


async def test_registry_unregistered_dataset_returns_guidance():
    payload, errors = await fetch_with_fallback("unknown", {})

    assert payload is None
    assert errors == ["未配置数据源: unknown"]


async def test_registry_market_snapshot_priority_registered():
    assert SOURCE_PRIORITY["market_snapshot"] == ("sina",)
