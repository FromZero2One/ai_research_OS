"""T2 红旗检查真实数据验证：茅台零误报 + 高商誉票命中 + 增速背离抽查。

用法（backend 目录下）：.venv\\Scripts\\python tools/verify_red_flags.py
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")


async def main() -> None:
    from core.proxy_cleanup import clean_proxy_env

    clean_proxy_env()

    from sqlalchemy import select

    from core.database import managed_session
    from market.models import FinancialMetric
    from screener.fact_checks import run_fact_checks
    from screener.service import _growth_inputs, _latest_financials

    checks = [
        {
            "check": "cash_coverage",
            "metric": "cash_ratio",
            "threshold": 1.0,
        },
        {"check": "receivable_divergence", "threshold": 20.0},
        {"check": "inventory_divergence", "threshold": 20.0},
        {"check": "goodwill_ratio", "threshold": 30.0},
    ]

    async with managed_session() as db:
        # 商誉最高的几只 + 茅台
        top_sy = (
            (
                await db.execute(
                    select(FinancialMetric.ticker)
                    .where(
                        FinancialMetric.metric_name == "goodwill_ratio",
                        FinancialMetric.fiscal_year == 2026,
                        FinancialMetric.fiscal_period == "Q3",
                    )
                    .order_by(FinancialMetric.metric_value.desc())
                    .limit(3)
                )
            )
            .scalars()
            .all()
        )
        tickers = ["600519", *top_sy]
        print("验证票:", tickers, flush=True)

        rows = (
            (
                await db.execute(
                    select(FinancialMetric).where(
                        FinancialMetric.ticker.in_(tickers),
                        FinancialMetric.fiscal_year.in_((2025, 2026)),
                        FinancialMetric.fiscal_period.in_(("Q3",)),
                        FinancialMetric.metric_name.in_(
                            {
                                "accounts_receivable",
                                "inventory",
                                "revenue",
                                "goodwill_ratio",
                                "cash_ratio",
                                "revenue_growth",
                                "total_assets",
                            }
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )

        by_ticker: dict[str, list] = {}
        for m in rows:
            by_ticker.setdefault(m.ticker, []).append(m)

        growth_map = await _growth_inputs(db, tickers, 2026, "Q3")

        for ticker in tickers:
            fin = _latest_financials(by_ticker.get(ticker, []))
            for g, v in growth_map.get(ticker, {}).items():
                fin.setdefault(g, v)
            results = await run_fact_checks(checks, fin)
            red = [
                r
                for r in results
                if r["check"] in ("receivable_divergence", "inventory_divergence", "goodwill_ratio")
            ]
            print(f"\n{ticker}:")
            for r in red:
                print(f"  {r['criterion']}: {r['result']} — {r['detail']}")


if __name__ == "__main__":
    asyncio.run(main())
