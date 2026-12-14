"""新浪日线灌库（WP-C 回测可信度修复）：不复权 close + 后复权 adjusted_close + 流通股本。

用法（cd backend）：
    # 指定清单（不做板块过滤，便于放控制组票）+ 清掉旧口径历史行
    .venv\\Scripts\\python tools\\pull_daily_sina.py --tickers 600519,601288 --purge-history

    # 全市场分片（可开多个进程并行，各跑 1/N；每批一次提交，中断重跑自动续）
    .venv\\Scripts\\python tools\\pull_daily_sina.py --source pg --shard 0 --total 4 --purge-history

票池来源（优先级从高到低）：--tickers 显式清单 > --file 每行一只 > --source
pg（本地价表 DISTINCT）/ akshare（stock_info_a_code_name 全市场代码表）。
--source / --file 会按 pool.board_of 过滤，只留主板 + 创业板 + 科创板（非 A 股
代码混进价表是本轮修复要解决的污染问题之一）；显式 --tickers 不过滤。

口径：close = 不复权真实成交价，adjusted_close = close × 当日生效 hfq 因子，
outstanding_share = 流通股本。断点续传按「区间内 ≥200 根带 adjusted_close」判定，
旧外部库的行该列为空，因此不会被当成已完成。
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

from sqlalchemy import distinct, select  # noqa: E402

from core.database import managed_session  # noqa: E402
from market.models import StockPrice  # noqa: E402
from screener import backtest_data as bd  # noqa: E402
from screener.pool import board_of  # noqa: E402


def _bar(done: int, total: int, width: int = 28) -> str:
    filled = int(width * done / total) if total else 0
    return f"[{'#' * filled}{'-' * (width - filled)}] {done}/{total}"


def _board_filter(tickers: list[str]) -> list[str]:
    kept = [t for t in tickers if board_of(t) is not None]
    dropped = [t for t in tickers if board_of(t) is None]
    print(
        f"板块过滤：保留 {len(kept)} 只，剔除 {len(dropped)} 只非 A 股代码"
        f"（例：{','.join(dropped[:8])}）",
        flush=True,
    )
    return kept


async def _from_pg() -> list[str]:
    async with managed_session() as db:
        rows = (
            (await db.execute(select(distinct(StockPrice.ticker)).order_by(StockPrice.ticker)))
            .scalars()
            .all()
        )
    print(f"票池来源 本地价表 DISTINCT：{len(rows)} 只", flush=True)
    return list(rows)


async def _from_akshare() -> list[str]:
    from screener.ingest import _AKSHARE_PROLOGUE, _run_child

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + "df = ak.stock_info_a_code_name()\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), '
        "ensure_ascii=False, default=str))\n"
    )
    rows = await asyncio.to_thread(_run_child, code, 300)
    if not rows:
        raise RuntimeError("akshare 全市场代码表拉取失败")
    out = [str(r.get("code", "")).strip().zfill(6) for r in rows]
    print(f"票池来源 akshare 全市场代码表：{len(out)} 只", flush=True)
    return [t for t in out if t]


async def _resolve_tickers(a: argparse.Namespace) -> list[str]:
    if a.tickers:
        tickers = [t.strip().zfill(6) for t in a.tickers.split(",") if t.strip()]
        print(f"票池来源 显式清单：{len(tickers)} 只（不做板块过滤）", flush=True)
        return sorted(set(tickers))
    if a.file:
        lines = Path(a.file).read_text(encoding="utf-8").splitlines()
        tickers = [ln.strip().zfill(6) for ln in lines if ln.strip() and not ln.startswith("#")]
        print(f"票池来源 文件 {a.file}：{len(tickers)} 只", flush=True)
    elif a.source == "akshare":
        tickers = await _from_akshare()
    else:
        tickers = await _from_pg()
    if not a.no_board_filter:
        tickers = _board_filter(tickers)
    return sorted(set(tickers))


async def main(a: argparse.Namespace) -> None:
    tickers = await _resolve_tickers(a)
    if a.total > 1:
        tickers = [t for t in tickers if int(t) % a.total == a.shard]
    print(f"本次分片 shard={a.shard}/{a.total} 票数：{len(tickers)}", flush=True)
    if not tickers:
        print("无可拉取票，退出", flush=True)
        return
    if a.dry_run:
        print("dry-run：只列票池，不拉取", flush=True)
        return

    t0 = time.time()
    state = {"done": 0}

    def _progress(batch_idx: int, total_batches: int, n_tickers: int) -> None:
        state["done"] += n_tickers
        elapsed = time.time() - t0
        per = elapsed / max(state["done"], 1)
        eta = per * (len(tickers) - state["done"])
        print(
            f"{_bar(state['done'], len(tickers))} 批 {batch_idx}/{total_batches} "
            f"本批 {n_tickers} 只 | 已用 {elapsed / 60:.1f}min 预计剩余 {eta / 60:.1f}min",
            flush=True,
        )

    async with managed_session() as db:
        result = await bd.fetch_daily_from_sina(
            db,
            tickers,
            a.start,
            a.end,
            batch_size=a.batch_size,
            child_timeout=a.child_timeout,
            purge_history=a.purge_history,
            on_progress=_progress,
        )
    mins = (time.time() - t0) / 60
    rows = sum(result.values())
    print(
        f"\n=== 完成：落库 {len(result)}/{len(tickers)} 只 / {rows} 行，"
        f"总耗时 {mins:.1f}min，均速 {mins * 60 / max(len(result), 1):.1f}s/只 ===",
        flush=True,
    )
    missing = [t for t in tickers if t not in result]
    if missing:
        print(
            f"未落库 {len(missing)} 只（失败或区间内无数据）：{','.join(missing[:20])}", flush=True
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", type=str, default="", help="逗号分隔显式清单（不做板块过滤）")
    ap.add_argument("--file", type=str, default="", help="每行一只代码的清单文件")
    ap.add_argument("--source", choices=["pg", "akshare"], default="pg")
    ap.add_argument("--no-board-filter", action="store_true", help="关闭板块过滤")
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--total", type=int, default=1)
    ap.add_argument("--start", type=str, default="2010-01-01")
    ap.add_argument("--end", type=str, default=date.today().isoformat())
    ap.add_argument("--batch-size", type=int, default=25, help="单个子进程内串行拉取的票数")
    ap.add_argument("--child-timeout", type=int, default=1800)
    ap.add_argument(
        "--purge-history",
        action="store_true",
        help="按票清空全部历史行再插（旧外部库前复权口径必须清，避免两种口径混存）",
    )
    ap.add_argument("--dry-run", action="store_true", help="只解析票池不拉取")
    args = ap.parse_args()
    if args.shard >= args.total:
        ap.error("--shard 必须小于 --total")
    args.start = date.fromisoformat(args.start)
    args.end = date.fromisoformat(args.end)
    asyncio.run(main(args))
