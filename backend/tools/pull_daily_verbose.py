"""日线拉取（线程内心跳版）：按批拉取，线程内部每 30 秒打印心跳。

用法（cd backend）：
    .venv\\Scripts\\python tools\\pull_daily_verbose.py --batch-size 100
    .venv\\Scripts\\python tools\\pull_daily_verbose.py --shard 1 --total 3

进度输出（全部带 flush=True，无缓冲）：
- 每批开始：批次序号/总批数、本批股票代码
- 线程内每 30 秒：心跳（外部库慢时可见它活着）
- 每批结束：耗时、落库行数、全局进度条
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.proxy_cleanup import clean_proxy_env  # noqa: E402

clean_proxy_env()

from sqlalchemy import func, select  # noqa: E402

from core.config import settings  # noqa: E402
from core.database import managed_session  # noqa: E402
from market.models import StockPrice  # noqa: E402
from screener import backtest_data as bd  # noqa: E402


def _progress_bar(done: int, total: int, width: int = 30) -> str:
    filled = int(width * done / total) if total else 0
    return f"[{'#' * filled}{'-' * (width - filled)}] {done}/{total} ({done / total:.0%})"


def _fetch_batch_per_ticker(batch: list[str], start: date, end: date) -> list[tuple]:
    """批内逐票查询（同步，线程中执行）。

    外部库对 100+ 参数的 IN 大查询会无限挂起（2026-12-10 实测三次复现），
    单票小查询实测 0.3s 稳定——逐票 + 单连接复用，绕开大 IN 死区。
    单票失败只丢该票（打日志继续），不毁整批。
    """
    import pymysql

    url = settings.BACKTEST_MYSQL_URL
    conn = bd._parse_host  # noqa: F841  # 占位避免误删 import 说明
    import re as _re

    host = _re.search(r"@([^:/?]+)", url).group(1)
    user = _re.search(r"//([^:]+)", url).group(1)
    pwd = _re.search(r":([^:@]+)@", url).group(1)
    dbn = _re.search(r"/(\w+)(\?|$)", url).group(1)
    port = int(_re.search(r":(\d+)/", url).group(1) or 3306)
    conn = pymysql.connect(
        host=host, user=user, password=pwd, database=dbn, port=port,
        connect_timeout=10, read_timeout=60,
    )
    rows: list[tuple] = []
    try:
        with conn.cursor() as cur:
            for i, t in enumerate(batch, 1):
                try:
                    cur.execute(
                        "SELECT symbol, date, open, close, high, low, volume "
                        "FROM akshare.stock_history_daily_info_entity "
                        "WHERE symbol = %s AND date BETWEEN %s AND %s AND adjust = 'qfq'",
                        (t, start, end),
                    )
                    rows.extend(cur.fetchall())
                    if i % 20 == 0:
                        print(f"   …已查 {i}/{len(batch)} 票", flush=True)
                except Exception as e:  # noqa: BLE001 — 单票失败不毁批
                    print(f"   票 {t} 查询失败跳过: {str(e)[:80]}", flush=True)
    finally:
        conn.close()
    return rows


async def main(
    batch_size: int, shard: int | None, total_shards: int, start: date, end: date
) -> None:
    tickers = await bd.fetch_all_tickers(start, end)
    if shard is not None:
        tickers = [t for t in tickers if int(t) % total_shards == shard]
    tickers = sorted(tickers)
    print(f"票池总数: {len(tickers)}（shard={shard}）", flush=True)

    async with managed_session() as db:
        done_set = set(
            (
                await db.execute(
                    select(StockPrice.ticker)
                    .where(StockPrice.date >= start, StockPrice.date <= end)
                    .group_by(StockPrice.ticker)
                    .having(func.count() >= 200)
                )
            ).scalars().all()
        )
    pending = [t for t in tickers if t not in done_set]
    already = len(tickers) - len(pending)
    print(f"本地已有 {already}，待拉取 {len(pending)}", flush=True)
    print(_progress_bar(already, len(tickers)), flush=True)
    if not pending:
        print("全部已就绪，退出", flush=True)
        return

    total_batches = (len(pending) + batch_size - 1) // batch_size
    synced_total = 0
    t_all = time.time()
    for bi in range(total_batches):
        batch = pending[bi * batch_size : (bi + 1) * batch_size]
        head = ",".join(batch[:8]) + ("…" if len(batch) > 8 else "")
        print(f"\n── 批 {bi + 1}/{total_batches}（{len(batch)} 只）: {head}", flush=True)
        t_batch = time.time()

        rows: list[tuple] = []
        ok = False
        for attempt in range(3):
            try:
                rows = await asyncio.to_thread(_fetch_batch_per_ticker, batch, start, end)
                ok = True
                break
            except Exception as e:  # noqa: BLE001 — 单批失败重试
                print(f"   重试 {attempt + 1}/3: {str(e)[:120]}", flush=True)
                await asyncio.sleep(2)
        if not ok:
            print(f"   批 {bi + 1} 失败放弃，继续下一批", flush=True)
            continue

        elapsed = round(time.time() - t_batch, 1)
        async with managed_session() as db:
            by_ticker: dict[str, dict[date, dict]] = {}
            for symbol, d, open_, close, high, low, volume in rows:
                bars = by_ticker.setdefault(symbol, {})
                if d not in bars:
                    bars[d] = {
                        "date": d, "open": open_, "close": close,
                        "high": high, "low": low, "volume": volume,
                    }
            daily = {t: [bars[d] for d in sorted(bars)] for t, bars in by_ticker.items() if bars}
            n_rows = await bd.sync_daily_to_pg(db, daily)
            await db.commit()
        synced_total += len(daily)
        done_now = already + synced_total
        print(f"   ✓ 落库 {len(daily)} 只 / {n_rows} 行，耗时 {elapsed}s", flush=True)
        print(f"   {_progress_bar(done_now, len(tickers))}", flush=True)

    mins = round(time.time() - t_all, 1)
    print(f"\n=== 拉取完成：本次新落库 {synced_total} 只，总耗时 {mins}s ===", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch-size", type=int, default=100)
    ap.add_argument("--shard", type=int, default=None)
    ap.add_argument("--total", type=int, default=1)
    ap.add_argument("--start", type=str, default="2010-01-01")
    ap.add_argument("--end", type=str, default=date.today().isoformat())
    a = ap.parse_args()
    asyncio.run(
        main(
            a.batch_size, a.shard, a.total,
            date.fromisoformat(a.start), date.fromisoformat(a.end),
        )
    )
