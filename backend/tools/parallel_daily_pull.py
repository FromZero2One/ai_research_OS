"""日线并行拉取分片进程（方案 A）：与主回测进程协同，按 ticker 分片拉取剩余日线。

用法（cd backend）：
    .venv\\Scripts\\python tools\\parallel_daily_pull.py --shard 1 --total 3
    # shard 从 0 开始；shard=1/total=3 拉 ticker 哈希 % 3 == 1 的未拉取票

特性：
- 复用 backtest_data.fetch_daily_from_mysql（断点续传：≥200 根跳过）
- 分片按 ticker 字符串取模，与主进程及兄弟进程零交集
- 拉完自动退出
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.proxy_cleanup import clean_proxy_env  # noqa: E402

clean_proxy_env()

from sqlalchemy import select  # noqa: E402

from core.database import managed_session  # noqa: E402
from screener import backtest_data  # noqa: E402


async def main(shard: int, total: int, start: date, end: date) -> None:
    # 票池口径与主回测一致：外部库全市场
    tickers = await backtest_data.fetch_all_tickers(start, end)
    mine = sorted(t for t in tickers if int(t) % total == shard)
    print(f"[shard {shard}/{total}] 分片票数: {len(mine)}", flush=True)
    if not mine:
        return

    # 本地已就绪的跳过（与主进程断点续传同口径，双保险）
    from sqlalchemy import func

    from market.models import StockPrice

    async with managed_session() as db:
        done = set(
            (
                await db.execute(
                    select(StockPrice.ticker)
                    .where(StockPrice.date >= start, StockPrice.date <= end)
                    .group_by(StockPrice.ticker)
                    .having(func.count() >= 200)
                )
            ).scalars().all()
        )
    pending = [t for t in mine if t not in done]
    already = len(mine) - len(pending)
    print(f"[shard {shard}/{total}] 本地已有 {already}，待拉取 {len(pending)}", flush=True)
    if not pending:
        return

    async with managed_session() as db:
        synced = await backtest_data.fetch_daily_from_mysql(db, pending, start, end)
    print(f"[shard {shard}/{total}] 完成落库 {synced} 只，退出", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, required=True)
    ap.add_argument("--total", type=int, default=3)
    ap.add_argument("--start", type=str, default="2010-01-01")
    ap.add_argument("--end", type=str, default=date.today().isoformat())
    a = ap.parse_args()
    asyncio.run(main(a.shard, a.total, date.fromisoformat(a.start), date.fromisoformat(a.end)))
