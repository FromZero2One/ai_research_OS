"""价表整表重建（回测可信度修复 · 方案 B）命令行入口。

流程（按序执行，每步都可单独重跑）：

    cd backend
    # 1 建空 staging 表 + 装载日志表（不碰生产表）
    .venv\\Scripts\\python tools\\rebuild_price_table.py prepare

    # 2 挂机灌数（可开多个进程分片并行；中断重跑自动续传）
    .venv\\Scripts\\python tools\\rebuild_price_table.py pull --shard 0 --total 3 ^
        > rebuild_shard0.out   # backend/*.out 已在 .gitignore 里

    # 3 一次性建回索引（用 stg_ 前缀，不动生产表；可反复重跑，已有的跳过）
    .venv\\Scripts\\python tools\\rebuild_price_table.py build-indexes

    # 4 全量验收（--deep 追加去重 + 复权序列连续性三条慢检查，各要几分钟）
    #   必须在建索引之后跑：验收清单里含「索引已全部建好」一项，先 verify 必然红
    .venv\\Scripts\\python tools\\rebuild_price_table.py verify --deep

    # 5 停掉后端（含每日行情同步定时任务）后换名，秒级完成
    .venv\\Scripts\\python tools\\rebuild_price_table.py swap --yes

    # 5' 万一换名后发现问题，一条命令反向改回去（旧表重新成为 stock_prices）
    .venv\\Scripts\\python tools\\rebuild_price_table.py rollback --yes

旧表换名后改名 stock_prices_old 原样留在库里，回退走 rollback；确认无误后由人工删除。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.proxy_cleanup import clean_proxy_env  # noqa: E402

clean_proxy_env()

from _db import connect  # noqa: E402  backend/tools/_db.py
from sqlalchemy import distinct, select  # noqa: E402

from core.database import managed_session  # noqa: E402
from market.models import StockPrice  # noqa: E402
from screener import backtest_data as bd  # noqa: E402
from screener import price_staging as ps  # noqa: E402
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
    """票池：--tickers 显式清单 > --file > --source（pg / akshare / union）。

    union 是 pg DISTINCT 与 akshare 当前上市清单的并集——单一来源都会缺一角：akshare
    只给当前上市清单（丢掉生产表里已退市的票），pg 丢掉新上市的票。注意并集只救得回
    "新上市"这一侧：实测新浪对已退市票只保留复权因子表，日线接口恒报 No value to
    decode，57 只退市票一行都取不到，这部分只能另找带退市数据的源。
    """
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
    elif a.source == "pg":
        tickers = await _from_pg()
    else:
        pg_part, ak_part = await _from_pg(), await _from_akshare()
        tickers = sorted(set(pg_part) | set(ak_part))
        print(
            f"票池来源 union：pg {len(set(pg_part))} ∪ akshare {len(set(ak_part))} "
            f"= {len(tickers)} 只",
            flush=True,
        )
    if not a.no_board_filter:
        tickers = _board_filter(tickers)
    return sorted(set(tickers))


async def _cmd_pull(conn, a: argparse.Namespace) -> None:
    if a.retry_thin > 0:
        thin, deleted = ps.retry_thin(conn, a.retry_thin)
        if thin:
            print(
                f"重拉 {len(thin)} 只短历史票（行数<{a.retry_thin}），已删 {deleted} 行", flush=True
            )
    tickers = await _resolve_tickers(a)
    if a.total > 1:
        tickers = [t for t in tickers if int(t) % a.total == a.shard]
    print(f"本次分片 shard={a.shard}/{a.total} 票数：{len(tickers)}", flush=True)
    if not tickers:
        print("无可拉取票，退出", flush=True)
        return
    if a.dry_run:
        print("dry-run：只解析票池，不拉取", flush=True)
        return

    t0 = time.time()
    state = {"done": 0}

    def _progress(batch_idx: int, total_batches: int, n_tickers: int) -> None:
        state["done"] += n_tickers
        elapsed = time.time() - t0
        eta = elapsed / max(state["done"], 1) * (len(tickers) - state["done"])
        print(
            f"{_bar(state['done'], len(tickers))} 批 {batch_idx}/{total_batches} "
            f"本批 {n_tickers} 只 | 已用 {elapsed / 60:.1f}min 预计剩余 {eta / 60:.1f}min",
            flush=True,
        )

    sink = ps.StagingSink(conn, min_rows=a.min_rows)
    pre_done = await sink.already_loaded()  # 续传跳过的票，与真正失败的票要分开报
    result = await bd.fetch_daily_from_sina(
        None,
        tickers,
        a.start,
        a.end,
        batch_size=a.batch_size,
        child_timeout=a.child_timeout,
        on_progress=_progress,
        sink=sink,
    )
    mins = (time.time() - t0) / 60
    rows = sum(result.values())
    skipped = [t for t in tickers if t in pre_done]
    fresh = [t for t in result if t not in pre_done]
    per = mins * 60 / max(len(fresh), 1)
    print(
        f"\n=== 完成：本次新灌 {len(fresh)} 只 / {rows} 行，续传跳过 {len(skipped)} 只，"
        f"总耗时 {mins:.1f}min，均速 {per:.1f}s/只 ===",
        flush=True,
    )
    missing = [t for t in tickers if t not in result and t not in pre_done]
    if missing:
        print(f"未落库 {len(missing)} 只：{','.join(missing[:20])}", flush=True)


def _cmd_prepare(conn, a: argparse.Namespace) -> None:
    made = ps.ensure_schema(conn)
    print(f"新建对象：{made or '无（已存在）'}", flush=True)
    diffs = ps.column_diff(conn, ps.PROD_TABLE, ps.STAGING_TABLE)
    print(f"列定义与生产表比对：{'完全一致' if not diffs else diffs}", flush=True)
    for t in (ps.STAGING_TABLE, ps.LOG_TABLE):
        print(
            f"  {t} 行数：{ps._scalar(conn, f'SELECT count(*) FROM {ps.q_ident(t)}')}", flush=True
        )


def _cmd_status(conn, a: argparse.Namespace) -> None:
    st = ps.staging_stats(conn)
    prod = ps._rows(
        conn,
        "SELECT count(*), count(DISTINCT ticker), min(date), max(date) "
        f"FROM {ps.q_ident(ps.PROD_TABLE)}",
    )[0]
    print(
        f"生产表 {ps.PROD_TABLE}：{prod[0]} 行 / {prod[1]} 只 / {prod[2]} ~ {prod[3]}", flush=True
    )
    print(
        f"staging  {ps.STAGING_TABLE}：{st['rows']} 行 / {st['tickers']} 只 / "
        f"{st['min_date']} ~ {st['max_date']}",
        flush=True,
    )
    print(
        f"  close<=0 {st['bad_close']} | adjusted_close 空 {st['null_adj']} | "
        f"股本空 {st['null_share']}",
        flush=True,
    )
    print(f"  日志表：{st['log_tickers']} 只 / {st['log_rows']} 行", flush=True)
    idx = ps._rows(conn, ps._IDX_SQL, (ps.SCHEMA, ps.STAGING_TABLE))
    print(f"  staging 索引：{sorted(r[0] for r in idx)}", flush=True)
    for t in (ps.PROD_TABLE, ps.STAGING_TABLE):
        sz = ps._scalar(conn, f"SELECT pg_size_pretty(pg_total_relation_size({ps.q_ident(t)!r}))")
        print(f"  {t} 占用：{sz}", flush=True)


def _cmd_verify(conn, a: argparse.Namespace) -> None:
    t0 = time.time()
    bad = ps.print_checks(
        ps.verify(conn, deep=a.deep, min_rows=a.min_rows, min_tickers=a.min_tickers)
    )
    print(f"验收耗时 {(time.time() - t0) / 60:.1f}min", flush=True)
    if bad:
        print("有 FAIL 级检查未通过，不能建索引 / 换名", flush=True)
        sys.exit(1)


def _cmd_build_indexes(conn, a: argparse.Namespace) -> None:
    t0 = time.time()
    print(
        f"开始建索引（maintenance_work_mem={a.maintenance_mb}MB，parallel={a.parallel}）",
        flush=True,
    )
    did = ps.build_indexes(conn, maintenance_mb=a.maintenance_mb, parallel=a.parallel)
    print(f"本次新建：{did or '无'}，耗时 {(time.time() - t0) / 60:.1f}min", flush=True)
    for name, sz in ps._rows(
        conn,
        "SELECT indexrelid::regclass::text, pg_size_pretty(pg_relation_size(indexrelid)) "
        "FROM pg_stat_user_indexes WHERE schemaname=%s AND relname=%s ORDER BY 1",
        (ps.SCHEMA, ps.STAGING_TABLE),
    ):
        print(f"  {name}: {sz}", flush=True)


def _cmd_swap(conn, a: argparse.Namespace) -> None:
    if not a.yes:
        print("换名会直接替换线上价表，必须显式加 --yes", flush=True)
        sys.exit(2)
    print("换名前复检：", flush=True)
    if ps.print_checks(ps.verify(conn, deep=False, min_rows=a.min_rows, min_tickers=a.min_tickers)):
        print("FAIL 级检查未通过，已拒绝换名", flush=True)
        sys.exit(1)
    for line in ps.swap(conn):
        print(f"  {line}", flush=True)
    print("\n换名后的 market.stock_prices：", flush=True)
    for name in ps._rows(conn, ps._IDX_SQL, (ps.SCHEMA, ps.PROD_TABLE)):
        print(f"  索引 {name[0]}", flush=True)
    print(
        f"旧表保留为 {ps.OLD_TABLE}，回退 = 把两张表反向改一次名；确认无误后人工删除。",
        flush=True,
    )


def _cmd_rollback(conn, a: argparse.Namespace) -> None:
    if not a.yes:
        print("回退同样是一次整表换名，必须显式加 --yes", flush=True)
        sys.exit(2)
    for line in ps.rollback(conn):
        print(f"  {line}", flush=True)
    print("\n回退后的 market.stock_prices：", flush=True)
    for name in ps._rows(conn, ps._IDX_SQL, (ps.SCHEMA, ps.PROD_TABLE)):
        print(f"  索引 {name[0]}", flush=True)
    stg_idx = sorted(r[0] for r in ps._rows(conn, ps._IDX_SQL, (ps.SCHEMA, ps.STAGING_TABLE)))
    print(f"  staging 索引：{stg_idx}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="价表整表重建（方案 B）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("prepare", help="建空 staging 表与装载日志表").set_defaults(fn=_cmd_prepare)
    sub.add_parser("status", help="生产表 / staging / 日志三方对照").set_defaults(fn=_cmd_status)

    pl = sub.add_parser("pull", help="新浪日线灌 staging 表")
    pl.add_argument("--tickers", type=str, default="")
    pl.add_argument("--file", type=str, default="")
    pl.add_argument("--source", choices=["union", "pg", "akshare"], default="union")
    pl.add_argument("--no-board-filter", action="store_true")
    pl.add_argument("--shard", type=int, default=0)
    pl.add_argument("--total", type=int, default=1)
    pl.add_argument("--start", type=str, default="2010-01-01")
    pl.add_argument("--end", type=str, default=date.today().isoformat())
    pl.add_argument("--batch-size", type=int, default=25)
    pl.add_argument("--child-timeout", type=int, default=1800)
    pl.add_argument(
        "--min-rows",
        type=int,
        default=200,
        help="续传判据：日志行数少于该值的票视为未完成（与生产路径同口径）",
    )
    pl.add_argument(
        "--retry-thin",
        type=int,
        default=0,
        help=">0 时先把日志行数少于该值的票从 staging 删掉重拉（全表扫，慎用）",
    )
    pl.add_argument("--dry-run", action="store_true")
    pl.set_defaults(fn=_cmd_pull)

    vf = sub.add_parser("verify", help="换名前验收")
    vf.add_argument("--deep", action="store_true", help="追加去重与复权因子单调性两条慢检查")
    vf.add_argument("--min-rows", type=int, default=8_000_000)
    vf.add_argument("--min-tickers", type=int, default=5000)
    vf.set_defaults(fn=_cmd_verify)

    bi = sub.add_parser("build-indexes", help="在 staging 表上建回索引（stg_ 前缀）")
    bi.add_argument("--maintenance-mb", dest="maintenance_mb", type=int, default=768)
    bi.add_argument("--parallel", type=int, default=2)
    bi.set_defaults(fn=_cmd_build_indexes)

    sw = sub.add_parser("swap", help="整表换名（旧表留 stock_prices_old）")
    sw.add_argument("--yes", action="store_true")
    sw.add_argument("--min-rows", type=int, default=8_000_000)
    sw.add_argument("--min-tickers", type=int, default=5000)
    sw.set_defaults(fn=_cmd_swap)

    rb = sub.add_parser("rollback", help="反向换名：旧表退回 stock_prices")
    rb.add_argument("--yes", action="store_true")
    rb.set_defaults(fn=_cmd_rollback)

    args = ap.parse_args()
    if hasattr(args, "start"):
        args.start = date.fromisoformat(args.start)
        args.end = date.fromisoformat(args.end)
    total = getattr(args, "total", 1)
    if total > 1 and getattr(args, "shard", 0) >= total:
        ap.error("--shard 必须小于 --total")

    conn = connect()
    try:
        out = args.fn(conn, args)
        if asyncio.iscoroutine(out):
            asyncio.run(out)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
