"""采集申万行业分类历史 → market.stock_industry_history（幂等 upsert）。

数据源：申万宏源 StockClassifyUse_stock.xls（requests verify=False，官方证书链在部分环境校验失败）。
行业代码→一级行业名称：用现有 market.stock_industry（申万一级）对「每只股票最新代码」
做多数投票反推，
覆盖不到的旧代码 industry_name 留 NULL（回测回退当前行业）。

用法（cd backend）：
    .venv\\Scripts\\python tools\\ingest_industry_history.py
"""

from __future__ import annotations

import asyncio
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg2  # noqa: E402
from psycopg2.extras import execute_values  # noqa: E402

from core.config import settings  # noqa: E402
from core.proxy_cleanup import clean_proxy_env  # noqa: E402
from screener.ingest import _AKSHARE_PROLOGUE, _run_child  # noqa: E402

_CODE = (
    _AKSHARE_PROLOGUE
    + "import requests, pandas as pd, json, io, warnings\n"
    + "warnings.filterwarnings('ignore')\n"
    + "url = 'https://www.swsresearch.com/swindex/pdf/SwClass2021/StockClassifyUse_stock.xls'\n"
    + "r = requests.get(url, timeout=60, verify=False, headers={'User-Agent': 'Mozilla/5.0'})\n"
    + "df = pd.read_excel(io.BytesIO(r.content), dtype={'股票代码': 'str', '行业代码': 'str'})\n"
    + "rows = [{'symbol': str(x).strip().zfill(6), 'start_date': str(d)[:10], "
    + "'industry_code': str(c).strip()} "
    + "for x, d, c in zip(df['股票代码'], df['计入日期'], df['行业代码'])]\n"
    + "print('__R__:' + json.dumps(rows))\n"
)


async def main() -> None:
    clean_proxy_env()
    rows = await asyncio.to_thread(_run_child, _CODE, 300)
    if not isinstance(rows, list) or not rows:
        raise RuntimeError(f"申万行业历史采集失败: {str(rows)[:150]}")

    conn = psycopg2.connect(settings.DATABASE_URL.replace("postgresql+asyncpg", "postgresql"))
    cur = conn.cursor()
    cur.execute("SELECT ticker, industry_name FROM market.stock_industry")
    cur_ind = dict(cur.fetchall())

    # 每只股票最新代码 → 当前一级行业名称（多数投票）
    latest: dict[str, tuple[str, str]] = {}
    for r in rows:
        s = r["symbol"]
        if s not in latest or r["start_date"] > latest[s][0]:
            latest[s] = (r["start_date"], r["industry_code"])
    code_votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for s, (_d, code) in latest.items():
        name = cur_ind.get(s)
        if name:
            code_votes[code][name] += 1
    code_name = {c: cnt.most_common(1)[0][0] for c, cnt in code_votes.items()}
    # 申万 6 位行业代码前两位即一级行业（如 71=计算机、48=银行、49=非银金融）；
    # 旧代码不在最新代码集合里时用前缀多数投票兜底。
    prefix_votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for code, name in code_name.items():
        prefix_votes[code[:2]][name] += 1
    prefix_name = {p: cnt.most_common(1)[0][0] for p, cnt in prefix_votes.items()}

    out = []
    for r in rows:
        s = r["symbol"]
        if len(s) != 6 or not s.isdigit() or not r["start_date"] or r["start_date"] == "NaT":
            continue
        code = r["industry_code"]
        name = code_name.get(code) or prefix_name.get(code[:2])
        out.append((s, r["start_date"], code, name))

    execute_values(
        cur,
        "INSERT INTO market.stock_industry_history "
        "(ticker, start_date, industry_code, industry_name) "
        "VALUES %s ON CONFLICT (ticker, start_date) DO UPDATE SET "
        "industry_code = EXCLUDED.industry_code, industry_name = EXCLUDED.industry_name, "
        "updated_at = now()",
        out,
        page_size=2000,
    )
    conn.commit()
    cur.execute(
        "SELECT count(*), count(DISTINCT ticker), count(industry_name) "
        "FROM market.stock_industry_history"
    )
    print("stock_industry_history 行数 / 票数 / 有名称:", cur.fetchone())
    conn.close()


if __name__ == "__main__":
    asyncio.run(main())
