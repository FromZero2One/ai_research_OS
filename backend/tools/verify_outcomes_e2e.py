"""T1 端到端验证：假 run → backfill_outcomes → 校验 run_outcomes 出数 → 清理。

用法（backend 目录下）：.venv\\Scripts\\python tools/verify_outcomes_e2e.py
验证完即删假 run（级联删 outcome），不留脏数据。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import sys
import uuid

sys.path.insert(0, ".")

from sqlalchemy import delete, select


async def main() -> None:
    from core.proxy_cleanup import clean_proxy_env

    clean_proxy_env()

    from core.database import managed_session
    from screener.models import RunOutcome, ScreenerJudgement, ScreenerRun
    from screener.outcomes import backfill_outcomes

    fake_id = uuid.uuid4()
    finished = dt.datetime.now(dt.UTC) - dt.timedelta(days=70)

    async with managed_session() as db:
        run = ScreenerRun(
            id=fake_id,
            status="completed",
            criteria_hash="e2e-verify",
            criteria_text="端到端验证假 run",
            mode="presets",
            started_at=finished.isoformat(),
            finished_at=finished.isoformat(),
        )
        db.add(run)
        await db.commit()
        db.add(
            ScreenerJudgement(
                run_id=fake_id,
                ticker="600519",
                name="贵州茅台",
                recommend=True,
                verdict="recommend",
                status="ok",
            )
        )
        await db.commit()

    try:
        result = await backfill_outcomes()
        print("backfill:", result)
        assert result["computed"] > 0, "回填未产出任何行"

        async with managed_session() as db:
            rows = (
                await db.execute(
                    select(RunOutcome)
                    .where(RunOutcome.run_id == fake_id)
                    .order_by(RunOutcome.horizon)
                )
            ).scalars().all()
            assert rows, "run_outcomes 无行"
            for o in rows:
                print(
                    f"  {o.ticker} {o.horizon}: ret={o.ret:.4f} bench={o.benchmark_ret:.4f} "
                    f"excess={o.excess:.4f} days={o.days_covered} status={o.status}"
                )
            horizons = {o.horizon for o in rows}
            assert "1m" in horizons and "3m" in horizons, f"到期 horizon 不全: {horizons}"
            assert "6m" not in horizons, "6m 未到期却出数"
            sample = rows[0]
            assert sample.ret is not None and sample.benchmark_ret is not None
            assert abs(sample.excess - (sample.ret - sample.benchmark_ret)) < 1e-9
        print("E2E OK")
    finally:
        async with managed_session() as db:
            await db.execute(delete(RunOutcome).where(RunOutcome.run_id == fake_id))
            await db.execute(delete(ScreenerJudgement).where(ScreenerJudgement.run_id == fake_id))
            await db.execute(delete(ScreenerRun).where(ScreenerRun.id == fake_id))
            await db.commit()
        print("cleanup done")


if __name__ == "__main__":
    asyncio.run(main())
