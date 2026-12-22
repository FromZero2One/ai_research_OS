"""备份 screener 遗留表（backtest_runs / portfolios / performance_snapshots / screener_rules）。

迁移 e5c1f7a9b3d2 会 DROP 这 4 张表，升级前先运行本脚本做只读备份。
非空表导出为 JSON 到 backups/legacy_screener_tables_YYYYMMDD.json；全部为空时只打印统计、不写文件。

用法（backend 目录，需 PG 已启动）：
    .venv\\Scripts\\python -X utf8 tools/backup_legacy_screener_tables.py
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path

from _db import connect

TABLES = [
    "backtest_runs",
    "portfolios",
    "performance_snapshots",
    "screener_rules",
]


def _json_default(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v)


def main() -> None:
    conn = connect()
    cur = conn.cursor()
    backup: dict[str, dict] = {}
    any_rows = False

    for table in TABLES:
        cur.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'screener' AND table_name = %s",
            (table,),
        )
        if cur.fetchone() is None:
            print(f"{table}: 不存在（跳过）")
            backup[table] = {"exists": False, "count": 0, "rows": []}
            continue

        cur.execute(f'SELECT count(*) FROM "screener"."{table}"')
        count = cur.fetchone()[0]
        rows: list[dict] = []
        if count:
            any_rows = True
            cur.execute(f'SELECT to_jsonb(t) FROM "screener"."{table}" t')
            rows = [r[0] for r in cur.fetchall()]
        backup[table] = {"exists": True, "count": count, "rows": rows}
        print(f"{table}: {count} 行")

    conn.close()

    if not any_rows:
        print("遗留表全部为空，无需写备份文件。")
        return

    root = Path(__file__).resolve().parents[2]
    out_dir = root / "backups"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"legacy_screener_tables_{date.today():%Y%m%d}.json"
    out_path.write_text(
        json.dumps(backup, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )
    print(f"已备份到 {out_path}")


if __name__ == "__main__":
    sys.exit(main())
