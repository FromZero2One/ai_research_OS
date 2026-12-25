"""Scheduled job: daily market data synchronization (market-wide A-share snapshot).

每天一次全市场快照（新浪 Market_Center，~5,400 只）→ 原始落盘 + 契约校验 →
批量 upsert 当日 OHLCV 与本地快照表（``market.stock_snapshot``）→ 复权回填。
快照采集与复权回填在 market/price_snapshot.py；快照表读写转换在 market/snapshot.py；
本模块只做管道编排、契约闸门、审计与 freshness 记录。
"""

from __future__ import annotations

import datetime as dt

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.database import managed_session
from core.logging import logger
from market.contracts import validate_market_snapshot
from market.ingest_log import record_ingest_run
from market.models import StockPrice
from market.price_snapshot import (
    _HEADERS,
    _MIN_SNAPSHOT_ROWS,
    _a_share_ticker_filter,
    _backfill_adjusted_close,
    _fetch_snapshot,
    _latest_trading_date,
)
from market.raw_landing import write_raw_payload
from market.service.shared import MARKET_FRESHNESS_TICKER, record_freshness
from market.snapshot import snapshot_rows_from_fetch, upsert_stock_snapshot
from market.sources import sina
from market.sources.registry import fetch_with_fallback

# asyncpg 单条语句绑定参数上限为 32767；StockPrice 批量 upsert 每行 12 个参数
# （含默认 uuid 主键与 source/adj_type），全市场 ~5,500 行拼成一条 multi-values INSERT 会超限
# （InterfaceError: the number of query arguments cannot exceed 32767）。
# 按每批 1000 行（12,000 参数）分批执行，留足余量。
_INSERT_BATCH_ROWS = 1000


def _clean_price_row(row: dict) -> dict:
    """只挑 stock_prices 列，避免快照字段（name/turnover/market_cap/...）混入价表。"""
    return {
        "ticker": row["ticker"],
        "date": row["date"],
        "open": row.get("open"),
        "high": row.get("high"),
        "low": row.get("low"),
        "close": row.get("close"),
        "volume": row.get("volume"),
        "outstanding_share": row.get("outstanding_share"),
        "adjusted_close": row.get("adjusted_close"),
        "source": row.get("source") or "sina",
        "adj_type": row.get("adj_type") or "raw+hfq",
    }


async def _upsert_price_batches(session, payload: list[dict]) -> int:
    """分批 upsert 当日行情（ON CONFLICT (ticker, date) DO UPDATE），返回写入行数。"""
    cleaned = [_clean_price_row(row) for row in payload]
    for start in range(0, len(cleaned), _INSERT_BATCH_ROWS):
        batch = cleaned[start : start + _INSERT_BATCH_ROWS]
        stmt = pg_insert(StockPrice).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=["ticker", "date"],
            set_={
                "open": stmt.excluded.open,
                "high": stmt.excluded.high,
                "low": stmt.excluded.low,
                "close": stmt.excluded.close,
                "volume": stmt.excluded.volume,
                "outstanding_share": stmt.excluded.outstanding_share,
                "source": stmt.excluded.source,
                "adj_type": stmt.excluded.adj_type,
                "adjusted_close": None,  # 重算：交给下方回填
            },
        )
        await session.execute(stmt)
    return len(cleaned)


async def _record_market_freshness(
    status: str, *, record_count: int | None = None, error_message: str | None = None
) -> None:
    """写市场级 freshness（ticker=__MARKET__，data_type=prices）；写入失败只告警。"""
    try:
        async with managed_session() as session:
            await record_freshness(
                session,
                MARKET_FRESHNESS_TICKER,
                "prices",
                record_count=record_count,
                status=status,
                error_message=error_message,
            )
    except Exception as e:  # noqa: BLE001 — freshness 写入失败不掩盖主流程
        logger.warning("Market data update: 写入 freshness 失败: %s", e)


async def market_data_update() -> dict:
    """全市场 A 股日更：一次快照 → 契约校验 → 落库价表 + 本地快照表。

    幂等：(ticker, date) 唯一约束 + ON CONFLICT DO UPDATE（同日重跑可纠正旧值）。
    非交易日/数据已最新（target < latest）→ 直接跳过，不制造假 bar；
    target == latest 时仍重抓快照，以便同日重跑修正错误 bar。
    完成后写市场级 ``data_freshness``（``__MARKET__`` / ``prices``）：
    成功 ``ok`` + 行数，已最新 ``ok`` + 0，跳过/异常 ``error`` + 原因。

    「已最新」判断只看 A 股票、且只看 <= 目标日的 bar：库里可能有
    非A股历史票（如遗留美股）或外部灌入的未来日期脏 bar（如 2099），
    全表 max(date) 会被它们顶掉导致日更永远跳过（历史故障根因）。
    """
    try:
        async with managed_session() as session:
            today = dt.date.today()
            latest = (
                await session.execute(
                    select(func.max(StockPrice.date)).where(
                        _a_share_ticker_filter(),
                        StockPrice.date <= today,
                    )
                )
            ).scalar()

        async with httpx.AsyncClient(headers=_HEADERS, timeout=20, trust_env=False) as client:
            target = await _latest_trading_date(client)
            if target is None:
                logger.warning("Market data update: 无法获取最近交易日，跳过")
                await _record_market_freshness("error", error_message="no_trading_date")
                return {"status": "skipped", "reason": "no_trading_date"}
            if latest is not None and target < latest:
                logger.info(
                    "Market data update: 最近交易日 %s 已覆盖（本地最新 %s），跳过",
                    target,
                    latest,
                )
                await _record_market_freshness("ok", record_count=0)
                return {"status": "up_to_date", "date": str(target), "rows": 0}
            started_at = dt.datetime.now(dt.UTC)

            async def _rows_fetcher() -> list[dict]:
                return await _fetch_snapshot(client)

            adapter = sina.SinaSnapshotAdapter(_rows_fetcher)
            source_payload, source_errors = await fetch_with_fallback(
                "market_snapshot",
                {sina.SOURCE: lambda: adapter.fetch(sina.DATASET, trade_date=target)},
            )
            if source_payload is None:
                error_text = "; ".join(source_errors) or "未知数据源错误"
                await record_ingest_run(
                    source=sina.SOURCE,
                    dataset="market_snapshot",
                    trade_date=target,
                    started_at=started_at,
                    finished_at=dt.datetime.now(dt.UTC),
                    status="failed",
                    error_message=error_text,
                )
                raise RuntimeError(error_text)

        rows = source_payload.rows or []
        source_name = source_payload.source
        fetched_at = source_payload.fetched_at
        artifact = None
        try:
            artifact = write_raw_payload(
                source_name, "market_snapshot", target, rows, fetched_at=fetched_at
            )
        except Exception as e:  # noqa: BLE001 — 原始落盘失败不阻断主流程
            logger.warning("Market data update: raw landing 落盘失败: %s", e)

        result = validate_market_snapshot(rows, min_rows=_MIN_SNAPSHOT_ROWS)
        if not result.ok:
            if not rows:
                reason = "empty_snapshot"
            elif len(rows) < _MIN_SNAPSHOT_ROWS:
                reason = "incomplete_snapshot"
            else:
                reason = "contract_rejected"
            detail = f"{reason}: " + "; ".join(result.errors)
            logger.warning("Market data update: 快照校验未通过（%s），跳过", detail)
            await record_ingest_run(
                source=source_name,
                dataset="market_snapshot",
                trade_date=target,
                started_at=started_at,
                finished_at=dt.datetime.now(dt.UTC),
                status="rejected",
                row_count=len(rows),
                content_hash=artifact.content_hash if artifact else None,
                file_path=artifact.file_path if artifact else None,
                error_message=detail,
            )
            await _record_market_freshness("error", error_message=detail[:300])
            return {
                "status": "skipped",
                "reason": reason,
                "date": str(target),
                "rows": len(rows),
            }

        settlements = {row["ticker"]: row.pop("_settlement", None) for row in rows}
        payload = [
            {
                "ticker": row["ticker"],
                "date": target,
                "open": row.get("open"),
                "high": row.get("high"),
                "low": row.get("low"),
                "close": row.get("close"),
                "volume": row.get("volume"),
                "outstanding_share": row.get("outstanding_share"),
                "adjusted_close": None,
                "source": row.get("source") or "sina",
                "adj_type": row.get("adj_type") or "raw+hfq",
            }
            for row in rows
        ]
        snapshot_rows = snapshot_rows_from_fetch(rows, target)
        async with managed_session() as session:
            await _upsert_price_batches(session, payload)
            await upsert_stock_snapshot(
                session, target, snapshot_rows, source=source_name, fetched_at=fetched_at
            )
            filled = await _backfill_adjusted_close(session, target, settlements)
            await record_freshness(
                session,
                MARKET_FRESHNESS_TICKER,
                "prices",
                record_count=len(payload),
                status="ok",
            )
            await session.commit()

        await record_ingest_run(
            source=source_name,
            dataset="market_snapshot",
            trade_date=target,
            started_at=started_at,
            finished_at=dt.datetime.now(dt.UTC),
            status="ok",
            row_count=len(payload),
            content_hash=artifact.content_hash if artifact else None,
            file_path=artifact.file_path if artifact else None,
            error_message="; ".join(source_errors) if source_errors else None,
        )
        logger.info(
            "Market data update: %s 批量写入 %d 只（复权回填 %d 只）", target, len(payload), filled
        )
        return {
            "status": "ok",
            "date": str(target),
            "rows": len(payload),
            "adjusted_filled": filled,
        }
    except Exception as e:
        await _record_market_freshness("error", error_message=str(e)[:300])
        raise
