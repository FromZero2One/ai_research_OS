"""回测数据准备 — 日线灌库（新浪不复权价 + 后复权因子 + 流通股本）+ 财务按期补拉 + 基准指数。

数据守则（spec 2026-10-23；2026-12-14 WP-C 改复权与股本口径）：
- 新浪口径：close = 不复权真实成交价（估值/市值口径），adjusted_close = close ×
  当日生效 hfq 因子（收益口径），outstanding_share = 流通股本（流通 A 股口径）
- 旧外部 MySQL 口径（qfq：close 即前复权价、无流通股本）为历史遗留，逐票重灌替换；
  两种口径不可混用于同一轮回测，重灌须走 sync_daily_to_pg(purge_history=True)
- 外部库有同票同日重复行 → 拉取侧去重
- 本地灌库幂等（先删同 ticker 日期范围再插）
- 历史财务按报告期调 ingest 的市场级拉取（SAVEPOINT 隔离单期失败）
- 外部 MySQL 凭据仅存 settings.BACKTEST_MYSQL_URL；to_thread + connect_timeout
"""

from __future__ import annotations

import asyncio
import datetime as dt
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable
from typing import Protocol

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logging import logger
from screener import backtest

# 报告期 → (报告期截止日字符串, 披露完成截止日)
_PERIOD_END = {"Q1": "0331", "Q2": "0630", "Q3": "0930", "Q4": "1231"}


def _period_from_date_str(date_str: str) -> str:
    """'20240930' → 'Q3'（按报告期截止月日映射）。"""
    md = date_str[4:8]
    return {"0331": "Q1", "0630": "Q2", "0930": "Q3", "1231": "Q4"}.get(md, "Q4")


def _period_date_str(year: int, period: str) -> str:
    return f"{year}{_PERIOD_END[period]}"


# ── 外部 MySQL 日线 ──────────────────────────────────────────────


def _fetch_daily_sync(url: str, tickers: list[str], start: dt.date, end: dt.date) -> list[tuple]:
    """同步拉取（线程池中执行）。SELECT 侧按日期范围过滤；重复行留待上层去重。"""
    import pymysql

    conn = pymysql.connect(
        host=_parse_host(url),
        user=_parse_user(url),
        password=_parse_password(url),
        database=_parse_db(url),
        port=_parse_port(url),
        connect_timeout=10,
        read_timeout=120,
    )
    try:
        with conn.cursor() as cur:
            placeholders = ",".join(["%s"] * len(tickers))
            cur.execute(
                "SELECT symbol, date, open, close, high, low, volume "
                f"FROM akshare.stock_history_daily_info_entity "
                f"WHERE symbol IN ({placeholders}) AND date BETWEEN %s AND %s AND adjust = 'qfq'",
                (*tickers, start, end),
            )
            return cur.fetchall()
    finally:
        conn.close()


def _parse_component(url: str, pattern: str, default: str) -> str:
    import re

    m = re.search(pattern, url)
    return m.group(1) if m else default


def _parse_host(url: str) -> str:
    return _parse_component(url, r"@([^:/?]+)", "127.0.0.1")


def _parse_user(url: str) -> str:
    return _parse_component(url, r"//([^:]+)", "root")


def _parse_password(url: str) -> str:
    return _parse_component(url, r":([^:@]+)@", "")


def _parse_db(url: str) -> str:
    return _parse_component(url, r"/(\w+)(\?|$)", "akshare")


def _parse_port(url: str) -> int:
    return int(_parse_component(url, r":(\d+)/", "3306"))


async def fetch_daily_from_mysql(
    db: AsyncSession, tickers: list[str], start: dt.date, end: dt.date
) -> int:
    """外部 MySQL 前复权日线 → 批量拉取并落库（500 只/批）。

    内存占用：单批 ~500 票 × ~1200 行 ≈ 60 万行，可接受；本地表行数即
    真实进度，中断可续（已落库的票跳过）。同票同日重复行去重；date 升序。
    返回本次新落库的票数。BACKTEST_MYSQL_URL 为空 → raise RuntimeError。
    """
    from core.config import settings

    if not settings.BACKTEST_MYSQL_URL:
        raise RuntimeError("BACKTEST_MYSQL_URL 未配置，无法拉取历史日线")

    # 断点续传：本地已有 5 年数据的票跳过
    from sqlalchemy import func, select

    from market.models import StockPrice

    done = set(
        (
            await db.execute(
                select(StockPrice.ticker)
                .where(StockPrice.date >= start, StockPrice.date <= end)
                .group_by(StockPrice.ticker)
                .having(func.count() >= 200)  # 5 年 ~1200 交易日；<200 视为不完整重拉
            )
        )
        .scalars()
        .all()
    )
    pending = [t for t in tickers if t not in done]
    logger.info(
        "回测日线：共 %d 只，本地已有 %d 只，待拉取 %d 只", len(tickers), len(done), len(pending)
    )

    synced = 0
    # 批量拉取：500 只/批，每批一个外部 MySQL 连接、一条 IN 查询
    # （逐只拉取在 5000 只票池上是 5000 次连接+查询，外部公共库扛不住）。
    # 落库仍按票分组去重灌入，每批提交一次：本地库即进度，崩溃不丢已完成批次。
    batch_size = 500
    total_batches = (len(pending) + batch_size - 1) // batch_size
    for batch_idx in range(total_batches):
        batch = pending[batch_idx * batch_size : (batch_idx + 1) * batch_size]
        rows: list[tuple] = []
        for attempt in range(3):
            try:
                rows = await asyncio.to_thread(
                    _fetch_daily_sync, settings.BACKTEST_MYSQL_URL, batch, start, end
                )
                break
            except Exception as e:  # noqa: BLE001 — 网络抖动重试（单批失败不应毁掉整个 run）
                if attempt == 2:
                    raise
                logger.warning(
                    "回测日线拉取重试 %d/3 批 %d: %s", attempt + 1, batch_idx + 1, str(e)[:120]
                )
                await asyncio.sleep(2 * (attempt + 1))
        if rows:
            by_ticker: dict[str, dict[dt.date, dict]] = {}
            for symbol, date, open_, close, high, low, volume in rows:
                bars = by_ticker.setdefault(symbol, {})
                bars[date] = {
                    "date": date,
                    "open": open_,
                    "close": close,
                    "high": high,
                    "low": low,
                    "volume": volume,
                }
            daily = {t: [bars[d] for d in sorted(bars)] for t, bars in by_ticker.items() if bars}
            await sync_daily_to_pg(db, daily)
            synced += len(daily)
        await db.commit()  # 每批立即提交：本地库即进度，崩溃不丢已完成部分
        logger.info(
            "回测日线批量拉取 批 %d/%d（%d 只，累计落库 %d 只）",
            batch_idx + 1,
            total_batches,
            len(batch),
            synced,
        )
    return synced


_all_tickers_cache: list[str] | None = None


async def fetch_all_tickers(start: dt.date, end: dt.date) -> list[str]:
    """全市场票池：优先轻量表 stock_name_entity（毫秒级），空则回退区间 DISTINCT 大表。

    大表（1600 万行）上做 DISTINCT 无索引、公共库上可能耗时数分钟，仅作兜底；
    结果进程内缓存，避免每次回测重复查询。
    """
    from core.config import settings

    if not settings.BACKTEST_MYSQL_URL:
        raise RuntimeError("BACKTEST_MYSQL_URL 未配置，无法拉取历史日线")

    global _all_tickers_cache
    if _all_tickers_cache:
        return _all_tickers_cache

    def _query(url: str) -> list[str]:
        import pymysql

        conn = pymysql.connect(
            host=_parse_host(url),
            user=_parse_user(url),
            password=_parse_password(url),
            database=_parse_db(url),
            port=_parse_port(url),
            connect_timeout=10,
            read_timeout=120,
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT DISTINCT symbol FROM akshare.stock_name_entity")
                rows = [r[0] for r in cur.fetchall()]
                if rows:
                    return rows
                cur.execute(
                    "SELECT DISTINCT symbol FROM akshare.stock_history_daily_info_entity "
                    "WHERE date BETWEEN %s AND %s AND adjust = 'qfq'",
                    (start, end),
                )
                return [r[0] for r in cur.fetchall()]
        finally:
            conn.close()

    _all_tickers_cache = await asyncio.to_thread(_query, settings.BACKTEST_MYSQL_URL)
    logger.info("全市场票池：%d 只（stock_name_entity）", len(_all_tickers_cache))
    return _all_tickers_cache


_INSERT_CHUNK = 1500  # asyncpg 单条语句最多 32767 个绑定参数，本表 10 列 → 每批不超过 1500 行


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
    from uuid import uuid4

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
            }
            for b in bars
        ]
        for i in range(0, len(payload), _INSERT_CHUNK):
            await db.execute(insert(StockPrice).values(payload[i : i + _INSERT_CHUNK]))
        total += len(bars)
    return total


# ── 新浪日线（不复权价 + 后复权因子 + 流通股本）─────────────────────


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
    from screener.ingest import _AKSHARE_PROLOGUE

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
    from screener.ingest import _run_child

    res = _run_child(_sina_child_code(symbols, start, end), timeout)
    if not isinstance(res, dict):
        raise RuntimeError(f"新浪日线子进程无有效返回：{str(res)[:150]}")
    return res


class PriceSink(Protocol):
    """落库出口的最小契约；staging 版由 screener/price_staging.StagingSink 实现。

    抽这个契约是因为整表重建要在一张没有索引的空表上用 COPY 灌数，落库方式与生产路径
    （AsyncSession + 先删后插）完全不同，而取数、复权、重试、进度这些逻辑两边一模一样。
    """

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
        payload: dict[str, dict] | None = None
        for attempt in range(3):
            try:
                payload = await asyncio.to_thread(
                    _fetch_sina_batch_sync, list(sym_of), start, end, child_timeout
                )
                break
            except Exception as e:  # noqa: BLE001 — 网络抖动重试（单批失败不应毁掉整轮）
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
        if sink is not None:
            n_rows = await sink.write_batch(daily)
            await sink.commit()
        else:
            n_rows = await sync_daily_to_pg(db, daily, purge_history=purge_history)
            await db.commit()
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


# ── 历史财务按期补拉 ─────────────────────────────────────────────


async def _load_financials_by_period(
    db: AsyncSession,
    periods: list[tuple[int, str]],
    asof_by_period: dict[tuple[int, str], dt.date] | None = None,
) -> dict[tuple[int, str], dict[str, list]]:
    """{(year, period): {ticker: [FinancialMetricEntry]}}（仅所需报告期）。

    Point-in-Time（截止日口径）：报告期法定披露截止日之后的调仓才可见。
    东财 yjbb 的“最新公告日期”是**滚动最新值**（历史期会被污染成后续期公告日），
    因此把公告日钳制到报告期截止日，避免历史期被整体误排除；缺失公告日同样按
    截止日处理（回测报告会声明口径）。
    """
    from market.domain import FinancialMetricEntry
    from market.models import FinancialMetric

    deadlines = backtest.build_disclosure_map()
    out: dict[tuple[int, str], dict[str, list]] = defaultdict(dict)
    for year, period in periods:
        rows = (
            (
                await db.execute(
                    select(FinancialMetric).where(
                        FinancialMetric.fiscal_year == year,
                        FinancialMetric.fiscal_period == period,
                    )
                )
            )
            .scalars()
            .all()
        )

        deadline = deadlines.get((year, period))
        # 同票同期取最晚公告日（期末报告/更正），作为该票该期的可见日
        announcements: dict[str, dt.date] = {}
        for m in rows:
            if m.announcement_date is None:
                continue
            previous = announcements.get(m.ticker)
            if previous is None or m.announcement_date > previous:
                announcements[m.ticker] = m.announcement_date

        asof = (asof_by_period or {}).get((year, period))
        by_ticker: dict[str, list] = defaultdict(list)
        for m in rows:
            announced = m.announcement_date or announcements.get(m.ticker)
            # 滚动公告日 → 钳制到本期披露截止日（截止日为空则沿用原值）
            if deadline is not None and announced is not None and announced > deadline:
                announced = deadline
            if asof is not None and announced is not None and announced > asof:
                continue
            by_ticker[m.ticker].append(
                FinancialMetricEntry(
                    fiscal_year=m.fiscal_year,
                    fiscal_period=m.fiscal_period,
                    metric_name=m.metric_name,
                    metric_value=m.metric_value,
                    announcement_date=m.announcement_date,
                )
            )
        out[(year, period)] = dict(by_ticker)
    return dict(out)


_REQUIRED_METRICS = ("eps", "total_assets", "operating_cash_flow")
# F10 主要指标族（ROIC/FCFF/流动比率等），至少出现一个才算该期已补齐
_F10_MARKERS = ("roic", "fcff", "current_ratio")


async def _missing_periods(
    db: AsyncSession, periods: list[tuple[int, str]]
) -> set[tuple[int, str]]:
    """periods 中缺少关键指标族（利润表/资产负债表/现金流）的报告期。"""
    from market.models import FinancialMetric

    if not periods:
        return set()
    present: dict[tuple[int, str], set[str]] = {}
    for year, period in periods:
        rows = (
            (
                await db.execute(
                    select(FinancialMetric.metric_name)
                    .where(
                        FinancialMetric.fiscal_year == year,
                        FinancialMetric.fiscal_period == period,
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        present[(year, period)] = set(rows)
    return {
        (y, p)
        for (y, p) in periods
        if not all(m in present[(y, p)] for m in _REQUIRED_METRICS)
        or not any(m in present[(y, p)] for m in _F10_MARKERS)
    }


async def _ingest_yjbb_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期业绩报表市场级拉取入库（复用 ingest 管线）。"""
    from screener.ingest import ingest_marketwide_yjbb

    return await ingest_marketwide_yjbb(db, date_str)


async def _ingest_zcfz_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期资产负债表入库（total_assets / total_liabilities / debt_to_equity）。"""
    from screener.ingest import ingest_marketwide_zcfz

    return await ingest_marketwide_zcfz(db, date_str)


async def _ingest_xjll_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期现金流量表入库（operating_cash_flow）。"""
    from screener.ingest import ingest_marketwide_xjll

    return await ingest_marketwide_xjll(db, date_str)


async def _ingest_main_finance_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期 F10 主要指标入库（ROIC/FCFF/利息保障等因子）。"""
    from screener.ingest import ingest_marketwide_main_finance

    return await ingest_marketwide_main_finance(db, date_str)


async def ensure_financial_periods(db: AsyncSession, periods: list[tuple[int, str]]) -> int:
    """对缺失的报告期补拉财务数据；单期失败 SAVEPOINT 隔离不阻塞其他期。

    返回成功补拉的期数。
    """
    missing = await _missing_periods(db, periods)
    if not missing:
        return 0
    ok = 0
    for year, period in sorted(missing):
        date_str = _period_date_str(year, period)
        ingested = False
        for label, loader in (
            ("yjbb", _ingest_yjbb_for_period),
            ("资产负债表", _ingest_zcfz_for_period),
            ("现金流量表", _ingest_xjll_for_period),
            ("F10 主要指标", _ingest_main_finance_for_period),
        ):
            try:
                await db.flush()
                async with db.begin_nested():
                    await loader(db, date_str)
                ingested = True
                logger.info("回测历史财务补拉完成 %s（%s）", date_str, label)
            except Exception as e:  # noqa: BLE001 — 单类失败降级
                logger.warning("回测历史财务补拉失败 %s（%s）: %s", date_str, label, e)
        if ingested:
            ok += 1
    return ok


# ── 基准指数 ─────────────────────────────────────────────────────


async def fetch_index_daily(start: dt.date, end: dt.date) -> list[dict]:
    """沪深300 指数日线（akshare stock_zh_index_daily）→ [{date, close}] 升序。"""
    import asyncio

    from screener.ingest import _AKSHARE_PROLOGUE, _run_child

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + "df = ak.stock_zh_index_daily(symbol='sh000300')\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), '
        "ensure_ascii=False, default=str))\n"
    )
    rows = await asyncio.to_thread(_run_child, code, 300)
    if not rows:
        raise RuntimeError(f"指数日线拉取失败: {rows!r}")
    out = []
    for r in rows:
        d = r.get("date")
        d = dt.date.fromisoformat(str(d)[:10])
        if start <= d <= end and r.get("close") is not None:
            out.append({"date": d, "close": float(r["close"])})
    out.sort(key=lambda x: x["date"])
    return out


async def fetch_bond_yield_history() -> list[dict]:
    """历史中国 10 年期国债收益率（回测估值锚用）。"""
    from screener.ingest import fetch_bond_rate_history

    return await fetch_bond_rate_history()


# ── 价格快照 / 总股本 / 基准收益 ────────────────────────────────


async def _price_dates_from_pg(db: AsyncSession, start: dt.date, end: dt.date) -> list[dt.date]:
    """区间内实际交易日历（从已灌入的日线推导）。"""
    from market.models import StockPrice

    rows = (
        (
            await db.execute(
                select(StockPrice.date)
                .where(StockPrice.date >= start, StockPrice.date <= end)
                .distinct()
                .order_by(StockPrice.date)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


async def _load_day_closes(db: AsyncSession, day: dt.date, tickers: list[str]) -> dict[str, float]:
    """某交易日各票前复权收盘价。"""
    from market.models import StockPrice

    rows = (
        await db.execute(
            select(StockPrice.ticker, StockPrice.close).where(
                StockPrice.date == day, StockPrice.ticker.in_(tickers)
            )
        )
    ).all()
    return {t: c for t, c in rows if c is not None}


async def _load_day_market(
    db: AsyncSession, day: dt.date, tickers: list[str]
) -> dict[str, tuple[float | None, float | None]]:
    """某交易日各票收盘价+成交量（一次双列查询，供回测预取合并用）。"""
    from market.models import StockPrice

    rows = (
        await db.execute(
            select(StockPrice.ticker, StockPrice.close, StockPrice.volume).where(
                StockPrice.date == day, StockPrice.ticker.in_(tickers)
            )
        )
    ).all()
    return {t: (c, v) for t, c, v in rows}


async def _load_day_volumes(
    db: AsyncSession, day: dt.date, tickers: list[str]
) -> dict[str, float | None]:
    """某交易日成交量（用于停牌/不可交易判断）。"""
    from market.models import StockPrice

    rows = (
        await db.execute(
            select(StockPrice.ticker, StockPrice.volume).where(
                StockPrice.date == day, StockPrice.ticker.in_(tickers)
            )
        )
    ).all()
    return {t: v for t, v in rows}


def _fetch_shares_sync(url: str) -> dict[str, float]:
    """外部库最新交易日的总股本快照（symbol → TOTAL_SHARES）。"""
    import pymysql

    conn = pymysql.connect(
        host=_parse_host(url),
        user=_parse_user(url),
        password=_parse_password(url),
        database=_parse_db(url),
        port=_parse_port(url),
        connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT v.symbol, v.TOTAL_SHARES FROM akshare.stock_value_entity v "
                "JOIN (SELECT max(TRADE_DATE) d FROM akshare.stock_value_entity) m "
                "ON v.TRADE_DATE = m.d "
                "WHERE v.TOTAL_SHARES IS NOT NULL AND v.TOTAL_SHARES > 0"
            )
            return {str(sym).strip(): float(sh) for sym, sh in cur.fetchall()}
    finally:
        conn.close()


async def _fetch_total_shares(db: AsyncSession, tickers: list[str]) -> dict[str, float]:
    """当前总股本（近似市值用）：外部库 stock_value_entity 最新快照优先，akshare 兜底。

    返回 {ticker: 总股本}；缺失的票不在返回中（该票 market_cap=None）。
    """
    from core.config import settings

    want = set(tickers)
    if settings.BACKTEST_MYSQL_URL:
        try:
            all_shares = await asyncio.to_thread(_fetch_shares_sync, settings.BACKTEST_MYSQL_URL)
            out = {t: all_shares[t] for t in want if all_shares.get(t, 0) > 0}
            if out:
                logger.info("总股本：外部库快照命中 %d/%d 只", len(out), len(want))
                return out
            logger.warning("外部库总股本快照为空，回退 akshare")
        except Exception as e:  # noqa: BLE001 — 外部库失败回退 akshare
            logger.warning("外部库总股本拉取失败，回退 akshare: %s", str(e)[:150])

    # 兜底：akshare 东财快照（可能被风控，失败则市值规则整体缺数据）
    from screener.ingest import _AKSHARE_PROLOGUE, _run_child

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + "df = ak.stock_zh_a_spot_em()\n"
        + 'cols = {"代码": "ticker", "总股本": "shares"}\n'
        + "df = df[list(cols)].rename(columns=cols)\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), '
        "ensure_ascii=False, default=str))\n"
    )
    try:
        rows = await asyncio.to_thread(_run_child, code, 300)
    except Exception as e:  # noqa: BLE001 — 兜底数据源失败不应毁掉整个回测
        logger.warning("总股本兜底拉取失败，市值规则将缺数据: %s", str(e)[:150])
        return {}
    if not rows:
        logger.warning("总股本拉取失败，市值规则将全部缺数据")
        return {}
    out: dict[str, float] = {}
    for r in rows:
        t = str(r.get("ticker", "")).strip()
        if t in want and r.get("shares") not in (None, "", "-"):
            try:
                out[t] = float(r["shares"])
            except (TypeError, ValueError):
                continue
    return out


def _bench_return(bench: list[dict], buy_day: dt.date, sell_day: dt.date) -> float:
    """基准在 [buy_day, sell_day] 的收益（取区间内首末收盘）。"""
    in_window = [b["close"] for b in bench if buy_day <= b["date"] <= sell_day]
    if len(in_window) < 2 or not in_window[0]:
        return 0.0
    return in_window[-1] / in_window[0] - 1.0
