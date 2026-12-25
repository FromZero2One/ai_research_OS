"""全市场 A 股日快照采集与复权回填（market 层，供日更管道调用）。

每天一次全市场快照（新浪 Market_Center，~5,400 只）→ 当日 OHLCV 数据与复权回填。
快照只给不复权收盘价，写完必须回填 adjusted_close：全表复权口径是 2026-12-14
整表重灌换来的，右端只要几天没复权值，回测结算价就无处取数（见 _backfill_adjusted_close）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import re

import httpx
from sqlalchemy import and_, or_, text

from core.logging import logger
from market.models import StockPrice

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
    ),
    "Referer": "https://finance.sina.com.cn",
}
_INDEX_URL = "https://hq.sinajs.cn/list=sh000001"
_SNAPSHOT_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData"
)
# 全市场 A 股快照正常约 5,400 行；低于此阈值视为接口残缺（只拿到部分页），
# 宁可不写也不要用残缺快照覆盖市场最新交易日。
_MIN_SNAPSHOT_ROWS = 1000

# 疑似除权的单日涨跌阈值（相对上一根不复权收盘）。取 0.21 而不是 0.10：
# 主板涨跌停正好是 ±10%，用 0.10 会把每个涨停日判成疑似除权（浮点比较也压不住），
# 科创板/创业板的日常涨跌幅上限是 ±20%，超过 21% 基本只可能是除权除息。
# 阈值以内的普通波动照补因子，阈值以外的宁缺毋错留 NULL。
_EX_EVENT_TOL = 0.21

# 除息日精确复权的 settlement 差异阈值：新浪昨收保留 3 位小数、日线收盘 2 位，
# 非除权日两者可能有 ±0.005 的舍入差；差异小于 0.5% 视为舍入噪声，不走精确公式，
# 避免每天累积 0.05% 的因子漂移。真实分红/送转除权日的差异远大于 0.5%。
_SETTLEMENT_EPS = 0.005

# 当日复权收盘 = 当日不复权收盘 × 该票最近一个已知的复权比值（adjusted_close / close）。
# 后复权因子只在除权除息日变，非除权日这个外推就是精确解；阈值内的行照补，超阈值的
# 行留 NULL 并告警，由回测侧的覆盖率闸门与停牌分支兜住。
# 已知局限：现金分红除息日的跌幅通常小于阈值，这类票当日沿用旧因子，复权价会带上
# 约等于股息率的误差（只影响该票当日与之后的水平线）；彻底修法要接除权事件表。
_ADJ_BACKFILL_SQL = text(
    """
    WITH today AS (
        SELECT s.ticker, s.close
        FROM market.stock_prices s
        WHERE s.date = :target AND s.adjusted_close IS NULL AND s.close > 0
    ),
    known AS (
        SELECT DISTINCT ON (s.ticker)
               s.ticker, s.close AS prev_close, s.adjusted_close AS prev_adj
        FROM market.stock_prices s
        JOIN today t ON t.ticker = s.ticker
        WHERE s.date < :target AND s.adjusted_close IS NOT NULL AND s.close > 0
        ORDER BY s.ticker, s.date DESC
    )
    UPDATE market.stock_prices sp
    SET adjusted_close = round((t.close * (k.prev_adj / k.prev_close))::numeric, 6)
    FROM today t
    JOIN known k ON k.ticker = t.ticker
    WHERE sp.ticker = t.ticker
      AND sp.date = :target
      AND sp.adjusted_close IS NULL
      AND abs(t.close / k.prev_close - 1.0) <= :tol
    RETURNING sp.ticker
    """
)


def _a_share_ticker_filter():
    """A 股前缀（0/3/6）的可走索引半开区间条件。

    与 ``ticker ~ '^[603]'`` 等价（排除 B 股 200/900、北交所与新三板 4/8 开头），
    但区间谓词能把条件推进 btree 索引，regex 只能全表过滤。
    """
    t = StockPrice.ticker
    return or_(
        and_(t >= "0", t < "1"),
        and_(t >= "3", t < "4"),
        and_(t >= "6", t < "7"),
    )


async def _latest_trading_date(client: httpx.AsyncClient) -> dt.date | None:
    """最近交易日：新浪指数行情文本内含 YYYY-MM-DD（收盘后即为当日）。"""
    resp = await client.get(_INDEX_URL)
    resp.raise_for_status()
    match = re.search(r"(\d{4}-\d{2}-\d{2})", resp.text)
    return dt.date.fromisoformat(match.group(1)) if match else None


async def _fetch_snapshot(client: httpx.AsyncClient) -> list[dict]:
    """全市场 A 股快照（分页，每页 80 只）：code/open/high/low/close/volume。"""
    rows: list[dict] = []
    page = 1
    max_pages = 200  # ~16,000 stocks; a non-terminating feed is an API glitch
    while True:
        if page > max_pages:
            raise RuntimeError(f"Sina snapshot exceeded {max_pages} pages — feed looks broken")
        data = None
        for attempt in range(3):
            try:
                resp = await client.get(
                    _SNAPSHOT_URL,
                    params={
                        "page": page,
                        "num": 80,
                        "sort": "symbol",
                        "asc": 1,
                        "node": "hs_a",
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception:  # noqa: BLE001 — 单页失败重试
                await asyncio.sleep(2 * (attempt + 1))
        if data is None:
            raise RuntimeError(f"Sina snapshot page {page} failed after retries")
        if not data:
            break
        for item in data:
            code = str(item.get("code") or "").strip()
            # 字段统一 _as_float：新浪行情可能返回字符串（"10.8"）或占位符 "-"，
            # 非法/非正收盘价直接跳过，避免把脏值写进 OHLCV。
            trade = _as_float(item.get("trade"))
            if len(code) != 6 or trade is None or trade <= 0:
                continue
            # 流通股本 = 流通市值 nmc（万元）× 1e4 / 现价；日更行必须带上，
            # 否则新写入的行 outstanding_share 为 NULL，回测最近日算不出流通市值/换手率。
            nmc = _as_float(item.get("nmc"))
            nmc_yuan = nmc * 1e4 if (nmc and nmc > 0) else None
            mktcap = _as_float(item.get("mktcap"))
            mktcap_yuan = mktcap * 1e4 if (mktcap and mktcap > 0) else None
            osh = nmc_yuan / trade if nmc_yuan else None
            name = item.get("name")
            if isinstance(name, str):
                name = name.strip() or None
            else:
                name = None
            rows.append(
                {
                    "ticker": code,
                    "name": name,
                    "open": _as_float(item.get("open")),
                    "high": _as_float(item.get("high")),
                    "low": _as_float(item.get("low")),
                    "close": trade,
                    "volume": _as_float(item.get("volume")),
                    "turnover": _as_float(item.get("turnoverratio")),
                    "outstanding_share": osh,
                    "market_cap": mktcap_yuan,
                    "float_market_cap": nmc_yuan,
                    # 昨收：非除权日 = 上一交易日收盘，除权除息日 = 交易所除权参考价。
                    # 用于除息日精确复权（见 _backfill_adjusted_close），落库前会剥掉。
                    "_settlement": _as_float(item.get("settlement")),
                }
            )
        page += 1
        await asyncio.sleep(0.3)  # 节流，避免触发新浪风控
    return rows


def _as_float(value) -> float | None:
    """快照字段转 float；空串/None/非数字 → None。"""
    if value in (None, "", "-"):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


async def _backfill_adjusted_close(
    session, target: dt.date, settlements: dict[str, float | None] | None = None
) -> int:
    """把当日 adjusted_close 为空的行补齐，返回补上的行数。

    两条路径：
    1. 除权除息日精确解：快照 settlement（除权参考价）与上一根收盘差异 > 0.5% 时，
       按 adjusted = close × prev_adj / settlement 计算——后复权因子在除权日按
       prev_close / 参考价 跳变，这是精确公式（含现金分红，不再有 ≈股息率的误差）。
    2. 其余行沿用「最近已知复权比值」外推（非除权日精确解；单日涨跌超 21% 的
       疑似除权留 NULL 并告警）。

    补不上的（疑似除权 / 无历史因子的新票）保持 NULL 并记警告——宁缺毋错：
    回退成不复权 close 会让下游在同一收益窗口里两种口径相除。
    """
    filled = 0
    if settlements:
        known = (
            await session.execute(
                text(
                    """
                    SELECT s.ticker, s.close, k.prev_close, k.prev_adj
                    FROM market.stock_prices s
                    JOIN LATERAL (
                        SELECT p.close AS prev_close, p.adjusted_close AS prev_adj
                        FROM market.stock_prices p
                        WHERE p.ticker = s.ticker AND p.date < :target
                          AND p.adjusted_close IS NOT NULL AND p.close > 0
                        ORDER BY p.date DESC LIMIT 1
                    ) k ON true
                    WHERE s.date = :target AND s.adjusted_close IS NULL AND s.close > 0
                    """
                ),
                {"target": target},
            )
        ).all()
        updates = []
        for ticker, close, prev_close, prev_adj in known:
            settle = settlements.get(ticker)
            if not settle or settle <= 0 or prev_close <= 0:
                continue
            if abs(prev_close / settle - 1.0) <= _SETTLEMENT_EPS:
                continue  # 非除权日（或舍入噪声），交给比值外推
            updates.append({"t": ticker, "d": target, "adj": round(close * prev_adj / settle, 6)})
        if updates:
            await session.execute(
                text(
                    "UPDATE market.stock_prices SET adjusted_close = :adj "
                    "WHERE ticker = :t AND date = :d AND adjusted_close IS NULL"
                ),
                updates,
            )
            filled += len(updates)

    result = await session.execute(_ADJ_BACKFILL_SQL, {"target": target, "tol": _EX_EVENT_TOL})
    filled += len(result.fetchall())
    remaining = (
        await session.execute(
            text(
                "SELECT count(*) FROM market.stock_prices "
                "WHERE date = :target AND adjusted_close IS NULL"
            ),
            {"target": target},
        )
    ).scalar()
    if remaining:
        sample = (
            (
                await session.execute(
                    text(
                        "SELECT ticker FROM market.stock_prices "
                        "WHERE date = :target AND adjusted_close IS NULL "
                        "ORDER BY ticker LIMIT 10"
                    ),
                    {"target": target},
                )
            )
            .scalars()
            .all()
        )
        logger.warning(
            "Market data update: %s 有 %d 只未补出 adjusted_close（疑似除权或无历史因子），样例 %s",
            target,
            remaining,
            ", ".join(sample),
        )
    return filled
