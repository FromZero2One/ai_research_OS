"""历史日线采集与落库 — 新浪不复权价 + 后复权因子 + 流通股本（market 单一入口）。

数据口径（spec 2026-10-23；2026-12-14 WP-C 改复权与股本口径）：
- 新浪口径：close = 不复权真实成交价（估值/市值口径），adjusted_close = close ×
  当日生效 hfq 因子（收益口径），outstanding_share = 流通股本（流通 A 股口径）
- 本模块是 A 股历史日线的唯一采集/解析/落库入口：实时单票补采（price_service）、
  批量补漏（backtest_data）、价表整表重建（rebuild_price_table）共用同一实现。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from bisect import bisect_right
from collections.abc import Callable
from typing import Protocol
from uuid import uuid4

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logging import logger
from market.ingest_log import record_ingest_run


def sina_symbol(ticker: str) -> str:
    """新浪代码：6 开头沪市加 sh，其余（0/3 开头的深市主板与创业板）加 sz。"""
    return ("sh" if ticker.startswith("6") else "sz") + ticker


def _as_date(value: object) -> dt.date | None:
    """新浪日期是字符串（日线 'YYYY-MM-DD'、因子表带 00:00:00）→ date。"""
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _as_float(value: object) -> float | None:
    """日线字段是 float64（缺失为 NaN）、因子字段是字符串 → float，NaN/非法值 None。"""
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return None if f != f else f


_INSERT_CHUNK = 1500  # asyncpg 单条语句最多 32767 个绑定参数，本表 12 列 → 每批不超过 1500 行


async def sync_daily_to_pg(
    db: AsyncSession, daily: dict[str, list[dict]], *, purge_history: bool = False
) -> int:
    """灌 market.stock_prices（幂等：同 ticker 先删再插）。返回写入行数。

    用 Core 批量 INSERT 而不是逐个 ORM 对象：实测 ORM add_all + flush 会退化成「一行
    一条 INSERT…RETURNING」，28k 行要十几分钟，全市场量级根本不可用。
    默认只删本批日期区间内的行；purge_history=True 时删该票全部历史行——旧数据是
    外部库前复权口径（close 即前复权价、无流通股本），与新浪口径（close 不复权 +
    adjusted_close 后复权）语义不同，重灌时必须整票清掉，否则两种口径混存。
    """
    from market.models import StockPrice

    total = 0
    for ticker, bars in daily.items():
        if not bars:
            continue
        stmt = delete(StockPrice).where(StockPrice.ticker == ticker)
        if not purge_history:
            dates = [b["date"] for b in bars]
            stmt = stmt.where(StockPrice.date >= min(dates), StockPrice.date <= max(dates))
        await db.execute(stmt)
        payload = [
            {
                "id": uuid4(),  # 显式给主键：批量 INSERT 不走 ORM 的 Python 侧默认值
                "ticker": ticker,
                "date": b["date"],
                "open": b.get("open"),
                "high": b.get("high"),
                "low": b.get("low"),
                "close": b["close"],
                "volume": b.get("volume"),
                "adjusted_close": b.get("adjusted_close"),
                "outstanding_share": b.get("outstanding_share"),
                "source": b.get("source") or "sina",
                "adj_type": b.get("adj_type") or "raw+hfq",
            }
            for b in bars
        ]
        for i in range(0, len(payload), _INSERT_CHUNK):
            await db.execute(insert(StockPrice).values(payload[i : i + _INSERT_CHUNK]))
        total += len(bars)
    return total


def build_price_rows(raw_rows: list[dict], factor_rows: list[dict]) -> list[dict]:
    """新浪不复权日线 + 后复权因子表 → 待灌库行（按日期升序）。

    close 保留不复权真实成交价（估值口径），adjusted_close = close × 当日生效因子
    （收益口径）。因子表按除权日给值且**除权日当日生效**（与 akshare 自带 hfq 序列
    逐日比对：当日生效误差仅两位小数舍入 9.9e-4，次日生效差 7%），故取「因子日 ≤
    当日」的最后一条前向填充；早于首个除权日一律用 1.0（新浪以 1900-01-01→1.0 行
    作上市基准因子）。
    丢弃日期不可解析、close 缺失或 ≤0、同票同日重复的行（非正价在下游不可用）。
    """
    factors: list[tuple[dt.date, float]] = []
    for r in factor_rows:
        fd = _as_date(r.get("date"))
        f = _as_float(r.get("hfq_factor"))
        if fd is not None and f is not None and f > 0:
            factors.append((fd, f))
    factors.sort()
    factor_dates = [d for d, _ in factors]
    seen: set[dt.date] = set()
    rows: list[dict] = []
    for r in raw_rows:
        day = _as_date(r.get("date"))
        close = _as_float(r.get("close"))
        if day is None or close is None or close <= 0 or day in seen:
            continue
        seen.add(day)
        idx = bisect_right(factor_dates, day) - 1
        factor = factors[idx][1] if idx >= 0 else 1.0
        rows.append(
            {
                "date": day,
                "open": _as_float(r.get("open")),
                "high": _as_float(r.get("high")),
                "low": _as_float(r.get("low")),
                "close": close,
                "volume": _as_float(r.get("volume")),
                "adjusted_close": round(close * factor, 6),
                "outstanding_share": _as_float(r.get("outstanding_share")),
            }
        )
    rows.sort(key=lambda row: row["date"])
    return rows


def _sina_child_code(symbols: list[str], start: dt.date, end: dt.date) -> str:
    """拼子进程代码：批内串行取不复权日线 + 后复权因子，单票失败只记该票错误。

    因子表接口不按请求日期过滤、整张返回，故它的 start 固定 1990 年以保证覆盖上市首日。
    """
    from market.akshare_executor import AKSHARE_PROLOGUE as _AKSHARE_PROLOGUE

    start_str, end_str = format(start, "%Y%m%d"), format(end, "%Y%m%d")
    return _AKSHARE_PROLOGUE + (
        "import json\n"
        "import akshare as ak\n"
        f"SYMS = {symbols!r}\n"
        f"START, END = {start_str!r}, {end_str!r}\n"
        "out = {}\n"
        "for sym in SYMS:\n"
        "    try:\n"
        "        raw = ak.stock_zh_a_daily(symbol=sym, start_date=START, end_date=END,\n"
        "                                  adjust='')\n"
        "        fac = ak.stock_zh_a_daily(symbol=sym, start_date='19900101',\n"
        "                                  end_date=END, adjust='hfq-factor')\n"
        "        out[sym] = {'bars': raw.to_dict('records'),\n"
        "                    'factors': fac.to_dict('records')}\n"
        "    except Exception as e:\n"
        "        out[sym] = {'err': str(e)[:150]}\n"
        "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
    )


def _fetch_sina_batch_sync(
    symbols: list[str], start: dt.date, end: dt.date, timeout: int = 1800
) -> dict[str, dict]:
    """一个子进程串行拉一批票（进程启动 ~2s 摊到整批；backend venv 内无 akshare）。"""
    from market.akshare_executor import run_akshare_payload

    res = run_akshare_payload(_sina_child_code(symbols, start, end), timeout=timeout)
    if not isinstance(res, dict):
        raise RuntimeError(f"新浪日线子进程无有效返回：{str(res)[:150]}")
    return res


async def fetch_ticker_history(
    ticker: str,
    start: dt.date | None = None,
    end: dt.date | None = None,
    timeout: int = 300,
) -> list[dict]:
    """单票新浪历史日线（不复权收盘 + 后复权收盘 + 流通股本），按日期升序。

    供实时行情补采复用；缺省拉全历史（1990 起）。单票失败抛 RuntimeError。
    """
    start = start or dt.date(1990, 1, 1)
    end = end or dt.date.today()
    if not (ticker.isdigit() and len(ticker) == 6):
        raise ValueError(f"unsafe A-share ticker: {ticker!r}")
    symbol = sina_symbol(ticker)
    payload = await asyncio.to_thread(_fetch_sina_batch_sync, [symbol], start, end, timeout)
    item = payload.get(symbol) or {}
    if item.get("err"):
        raise RuntimeError(f"新浪日线 {ticker} 拉取失败: {item['err']}")
    return build_price_rows(item.get("bars") or [], item.get("factors") or [])


class PriceSink(Protocol):
    """落库出口的最小契约；staging 版由 screener/price_staging.StagingSink 实现。"""

    async def already_loaded(self) -> set[str]: ...

    async def write_batch(self, daily: dict[str, list[dict]]) -> int: ...

    async def commit(self) -> None: ...


async def _pg_done_tickers(db: AsyncSession, start: dt.date, end: dt.date) -> set[str]:
    """生产表的断点续传判据：区间内已有 ≥200 根**带 adjusted_close** 的票视为已完成。

    旧外部库灌的行该列为空，因此不会被误判为已完成。
    """
    from sqlalchemy import func

    from market.models import StockPrice

    return set(
        (
            await db.execute(
                select(StockPrice.ticker)
                .where(
                    StockPrice.date >= start,
                    StockPrice.date <= end,
                    StockPrice.adjusted_close.isnot(None),
                )
                .group_by(StockPrice.ticker)
                .having(func.count() >= 200)
            )
        )
        .scalars()
        .all()
    )


async def fetch_daily_from_sina(
    db: AsyncSession | None,
    tickers: list[str],
    start: dt.date,
    end: dt.date,
    *,
    batch_size: int = 25,
    child_timeout: int = 1800,
    purge_history: bool = False,
    on_progress: Callable[[int, int, int], None] | None = None,
    sink: PriceSink | None = None,
) -> dict[str, int]:
    """新浪日线 → market.stock_prices（close 不复权 / adjusted_close 后复权 / 流通股本）。

    断点续传：区间内已有 ≥200 根**带 adjusted_close** 的票跳过——旧外部库灌的行该列
    为空，不会被误判为已完成。每批一个子进程、一次提交（本地库即进度，崩溃不丢已完成批次）。
    purge_history=True 时按票清空全部历史行再插：旧行是前复权口径，与本次的不复权口径
    不能混存。返回 {ticker: 落库行数}，失败或区间内无数据的票不在返回中。

    传 sink 时落库与断点续传判据全部交给 sink（整表重建走 staging 空表 + COPY），
    此时 db 可以不给；不传 sink 时行为与原来完全一致（db 必给）。
    """
    if sink is not None:
        done = await sink.already_loaded()
    else:
        if db is None:
            raise RuntimeError("落生产表要传 db，落 staging 要传 sink，二者必给其一")
        done = await _pg_done_tickers(db, start, end)
    pending = [t for t in tickers if t not in done]
    logger.info(
        "新浪日线：共 %d 只，已完成 %d 只，待拉取 %d 只", len(tickers), len(done), len(pending)
    )

    out: dict[str, int] = {}
    total_batches = (len(pending) + batch_size - 1) // batch_size
    for batch_idx in range(total_batches):
        batch = pending[batch_idx * batch_size : (batch_idx + 1) * batch_size]
        sym_of = {sina_symbol(t): t for t in batch}
        batch_started = dt.datetime.now(dt.UTC)
        payload: dict[str, dict] | None = None
        last_error: str | None = None
        for attempt in range(3):
            try:
                payload = await asyncio.to_thread(
                    _fetch_sina_batch_sync, list(sym_of), start, end, child_timeout
                )
                break
            except Exception as e:  # noqa: BLE001 — 网络抖动重试（单批失败不应毁掉整轮）
                last_error = str(e)[:300]
                if attempt == 2:
                    logger.error(
                        "新浪日线批 %d/%d 失败放弃: %s", batch_idx + 1, total_batches, str(e)[:150]
                    )
                else:
                    logger.warning(
                        "新浪日线重试 %d/3 批 %d: %s", attempt + 1, batch_idx + 1, str(e)[:150]
                    )
                    await asyncio.sleep(2 * (attempt + 1))
        if not payload:
            await record_ingest_run(
                source="sina",
                dataset="price_history",
                trade_date=end,
                started_at=batch_started,
                finished_at=dt.datetime.now(dt.UTC),
                status="failed",
                error_message=last_error or "子进程无有效返回",
            )
            continue
        daily: dict[str, list[dict]] = {}
        for sym, res in payload.items():
            ticker = sym_of.get(sym, sym[2:])
            if res.get("err"):
                logger.warning("新浪日线 %s 拉取失败跳过: %s", ticker, res["err"])
                continue
            bars = build_price_rows(res.get("bars") or [], res.get("factors") or [])
            if bars:
                daily[ticker] = bars
            else:
                logger.info("新浪日线 %s 区间内无可用数据", ticker)
        try:
            if sink is not None:
                n_rows = await sink.write_batch(daily)
                await sink.commit()
            else:
                n_rows = await sync_daily_to_pg(db, daily, purge_history=purge_history)
                await db.commit()
        except Exception as e:
            await record_ingest_run(
                source="sina",
                dataset="price_history",
                trade_date=end,
                started_at=batch_started,
                finished_at=dt.datetime.now(dt.UTC),
                status="failed",
                error_message=str(e),
            )
            raise
        await record_ingest_run(
            source="sina",
            dataset="price_history",
            trade_date=end,
            started_at=batch_started,
            finished_at=dt.datetime.now(dt.UTC),
            status="ok",
            row_count=n_rows,
        )
        for ticker, bars in daily.items():
            out[ticker] = len(bars)
        if on_progress:
            on_progress(batch_idx + 1, total_batches, len(daily))
        logger.info(
            "新浪日线 批 %d/%d（本批 %d 只 / %d 行，累计落库 %d 只）",
            batch_idx + 1,
            total_batches,
            len(daily),
            n_rows,
            len(out),
        )
    return out
