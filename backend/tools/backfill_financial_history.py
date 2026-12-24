"""P1 数据回补：2005-2026 全量历史财务灌库（yjbb/zcfz/xjll 三类市场级接口）。

用法（cd backend）：
    .venv\\Scripts\\python tools\\backfill_financial_history.py            # 全量 2005Q1-最新
    .venv\\Scripts\\python tools\\backfill_financial_history.py --start 2015  # 从 2015 起
    .venv\\Scripts\\python tools\\backfill_financial_history.py --only 20050331 20100630  # 指定期

特性：
- 按报告期逐期调 ingest_marketwide_*（每期 3 个接口），幂等（upsert 先删后插）
- 每期完成后立即 commit（中断可续，重跑跳过已有期）
- 逐期记录入库统计（家数/行数），结束时写覆盖率报告 JSON
- F10 深度因子按期尝试（ingest_marketwide_main_finance），失败/缺失不阻塞
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.proxy_cleanup import clean_proxy_env  # noqa: E402

clean_proxy_env()

from sqlalchemy import func, select  # noqa: E402

from core.database import managed_session  # noqa: E402
from core.logging import logger  # noqa: E402  # noqa: E402
from market.models import FinancialMetric  # noqa: E402
from screener import ingest  # noqa: E402
from screener.backtest_data import _missing_periods  # noqa: E402

START_YEAR = 2005
REPORT_PATH = (
    Path(__file__).resolve().parent.parent / "screener" / "reports" / "backfill-coverage.json"
)

LOADERS = (
    ("yjbb", ingest.ingest_marketwide_yjbb),
    ("zcfz", ingest.ingest_marketwide_zcfz),
    ("xjll", ingest.ingest_marketwide_xjll),
    ("f10", ingest.ingest_marketwide_main_finance),  # 深度因子，尽力而为
)

QUARTER_ENDS = ("0331", "0630", "0930", "1231")


def period_list(start_year: int, only: list[str] | None) -> list[str]:
    """报告期列表（YYYYMMDD），Q1/Q2/Q3/Q4；only 优先。"""
    if only:
        return only
    today = date.today()
    out: list[str] = []
    for y in range(start_year, today.year + 1):
        for md in QUARTER_ENDS:
            d = f"{y}{md}"
            if int(d) <= int(today.strftime("%Y%m%d")):
                out.append(d)
    return out


async def existing_periods() -> set[str]:
    """本地已有数据的报告期（任何指标 ≥1 行即视为已灌，重跑跳过）。"""
    async with managed_session() as db:
        rows = (
            await db.execute(
                select(
                    FinancialMetric.fiscal_year,
                    FinancialMetric.fiscal_period,
                    func.count().label("n"),
                ).group_by(FinancialMetric.fiscal_year, FinancialMetric.fiscal_period)
            )
        ).all()
        periods = {(y, p) for y, p, n in rows if n and n > 0}
        # 必须在 session 上下文内查询：放到 with 外会复用已关闭的 session，
        # 触发 SAWarning「non-checked-in connection」并泄漏连接。
        missing = await _missing_periods(db, sorted(periods))
    period_rank = {
        "Q1": "0331", "Q2": "0630", "Q3": "0930",
        "Q4": "1231", "Annual": "1231", "Semi": "0630",
    }
    return {
        f"{y}{period_rank.get(p, '1231')}"
        for y, p in periods - missing
    }


async def backfill(start_year: int, only: list[str] | None) -> None:
    periods = period_list(start_year, only)
    done = await existing_periods()
    todo = [p for p in periods if p not in done]
    print(f"报告期总数 {len(periods)}，本地已有 {len(done & set(periods))}，待回补 {len(todo)}")
    if not todo:
        print("全部已灌，退出")
        return

    stats: list[dict] = []
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        entry: dict = {"period": d, "loaders": {}}
        async with managed_session() as db:
            for name, loader in LOADERS:
                try:
                    t1 = time.time()
                    n = await loader(db, d)
                    await db.commit()
                    entry["loaders"][name] = {
                        "ok": True,
                        "rows_or_tickers": n,
                        "secs": round(time.time() - t1, 1),
                    }
                except Exception as e:  # noqa: BLE001 — 单类失败不阻塞其他接口/期次
                    entry["loaders"][name] = {"ok": False, "error": str(e)[:200]}
                    logger.warning("回补 %s %s 失败: %s", name, d, e)
        stats.append(entry)
        ok_names = [k for k, v in entry["loaders"].items() if v.get("ok")]
        mins = round((time.time() - t0) / 60, 1)
        ok = ",".join(ok_names) or "全部失败"
        print(f"[{i}/{len(todo)}] {d} 完成: {ok}（累计 {mins} 分钟）")
        # 每期落盘一次进度，中断后也能看到已完成的
        REPORT_PATH.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"回补完成，报告: {REPORT_PATH}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=START_YEAR)
    ap.add_argument("--only", nargs="*", help="指定报告期 YYYYMMDD，跳过常规序列")
    args = ap.parse_args()
    asyncio.run(backfill(args.start, args.only))


if __name__ == "__main__":
    main()
