"""采集沪深 A 股上市/退市日期 → market.stock_listing（幂等 upsert）。

用法（cd backend）：
    .venv\\Scripts\\python tools\\ingest_listing_dates.py
"""

from __future__ import annotations

import asyncio
import datetime as dt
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
    + "import akshare as ak, json\n"
    + "out = {}\n"
    + "for key, fn, kw in [\n"
    + "    ('sh_main', 'stock_info_sh_name_code', {'symbol': '主板A股'}),\n"
    + "    ('sh_star', 'stock_info_sh_name_code', {'symbol': '科创板'}),\n"
    + "    ('sz_a', 'stock_info_sz_name_code', {'symbol': 'A股列表'}),\n"
    + "    ('sh_delist', 'stock_info_sh_delist', {}),\n"
    + "    ('sz_delist', 'stock_info_sz_delist', {}),\n"
    + "]:\n"
    + "    try:\n"
    + "        out[key] = getattr(ak, fn)(**kw).to_dict('records')\n"
    + "    except Exception as e:\n"
    + "        out[key] = {'err': str(e)[:150]}\n"
    + "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)


def _d(v) -> dt.date | None:
    if not v:
        return None
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def build_rows(res: dict) -> list[tuple]:
    rows: dict[str, dict] = {}
    for key in ("sh_main", "sh_star"):
        for r in res.get(key) or []:
            t = str(r.get("证券代码") or "").strip()
            if len(t) == 6 and t.isdigit():
                rows[t] = {
                    "ticker": t,
                    "list_date": _d(r.get("上市日期")),
                    "delist_date": None,
                    "name": r.get("证券简称"),
                }
    for r in res.get("sz_a") or []:
        t = str(r.get("A股代码") or "").strip()
        if len(t) == 6 and t.isdigit():
            rows[t] = {
                "ticker": t,
                "list_date": _d(r.get("A股上市日期")),
                "delist_date": None,
                "name": r.get("A股简称"),
            }
    for key, code_col, date_col in (
        ("sh_delist", "公司代码", "暂停上市日期"),
        ("sz_delist", "证券代码", "终止上市日期"),
    ):
        for r in res.get(key) or []:
            t = str(r.get(code_col) or "").strip()
            if len(t) != 6 or not t.isdigit():
                continue
            row = rows.setdefault(
                t,
                {
                    "ticker": t,
                    "list_date": _d(r.get("上市日期")),
                    "delist_date": None,
                    "name": r.get("公司简称") or r.get("证券简称"),
                },
            )
            row["delist_date"] = _d(r.get(date_col))
            if row["list_date"] is None:
                row["list_date"] = _d(r.get("上市日期"))
    return [
        (r["ticker"], r["list_date"], r["delist_date"], r["name"])
        for r in sorted(rows.values(), key=lambda x: x["ticker"])
    ]


async def main() -> None:
    clean_proxy_env()
    res = await asyncio.to_thread(_run_child, _CODE, 300)
    if not isinstance(res, dict):
        raise RuntimeError(f"上市日期采集失败: {str(res)[:150]}")
    rows = build_rows(res)
    conn = psycopg2.connect(settings.DATABASE_URL.replace("postgresql+asyncpg", "postgresql"))
    cur = conn.cursor()
    execute_values(
        cur,
        "INSERT INTO market.stock_listing (ticker, list_date, delist_date, name) VALUES %s "
        "ON CONFLICT (ticker) DO UPDATE SET list_date = EXCLUDED.list_date, "
        "delist_date = EXCLUDED.delist_date, name = EXCLUDED.name, updated_at = now()",
        rows,
        page_size=1000,
    )
    conn.commit()
    cur.execute("SELECT count(*), count(list_date), count(delist_date) FROM market.stock_listing")
    print("stock_listing 行数 / 有上市日期 / 有退市日期:", cur.fetchone())
    conn.close()


if __name__ == "__main__":
    asyncio.run(main())
