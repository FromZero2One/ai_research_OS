"""T2 红旗数据回填：zcfz 扩字段（2026Q3+2025Q3）+ 商誉（2026Q3）。

用法（backend 目录下）：.venv\\Scripts\\python tools/backfill_red_flag_data.py
幂等：upsert_metrics_batch 按报告期覆盖。
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")


async def main() -> None:
    from core.proxy_cleanup import clean_proxy_env

    clean_proxy_env()

    from core.database import managed_session
    from screener.ingest import ingest_marketwide_sy, ingest_marketwide_zcfz

    for date in ("20260930", "20250930"):
        async with managed_session() as db:
            n = await ingest_marketwide_zcfz(db, date)
            await db.commit()
        print(f"zcfz {date}: {n} 家", flush=True)

    async with managed_session() as db:
        n = await ingest_marketwide_sy(db, "20260930")
        await db.commit()
    print(f"sy 20260930: {n} 家", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
