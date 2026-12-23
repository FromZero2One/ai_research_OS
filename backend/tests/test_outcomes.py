"""RunOutcome 测试 — 收益口径（后复权/停牌冻结/退市实记/无价格）+ 本地 adjusted_close 读取。"""

from __future__ import annotations

import datetime as dt

import pytest

from screener.outcomes import compute_outcome

pytestmark = pytest.mark.fast

BUY = dt.date(2026, 1, 5)
END = BUY + dt.timedelta(days=63)  # 2026-03-09
HORIZON_DAYS = 63  # ≈3 个月日历天


def _prices(closes: list[tuple[str, float]]) -> list[dict]:
    return [{"date": dt.date.fromisoformat(d), "close": c} for d, c in closes]


class TestComputeOutcome:
    def test_normal_full_horizon(self):
        """价格覆盖到 horizon 末 → ret = 末收盘/买入日收盘 - 1。"""
        prices = _prices(
            [
                ("2026-01-05", 10.0),
                ("2026-02-05", 11.0),
                ("2026-03-09", 12.0),  # 恰为 horizon 末
            ]
        )
        ret, days, status = compute_outcome(prices, BUY, HORIZON_DAYS, asof=dt.date(2026, 3, 10))
        assert status == "normal"
        assert days == HORIZON_DAYS
        assert ret == 12.0 / 10.0 - 1

    def test_normal_price_continues_beyond_end(self):
        """窗口末恰逢非交易日，但序列在 horizon 之后仍在交易 → normal。"""
        prices = _prices(
            [
                ("2026-01-05", 10.0),
                ("2026-03-07", 12.0),  # 窗口内最后交易日
                ("2026-03-20", 12.5),  # horizon 后仍在交易
            ]
        )
        ret, days, status = compute_outcome(prices, BUY, HORIZON_DAYS, asof=dt.date(2026, 3, 21))
        assert status == "normal"
        assert ret == 12.0 / 10.0 - 1
        assert days == HORIZON_DAYS

    def test_suspended_frozen_at_last_price(self):
        """窗口中途起停牌、horizon 内未复牌，但还在容忍期 → 冻结在最后收盘。"""
        prices = _prices(
            [
                ("2026-01-05", 10.0),
                ("2026-02-05", 11.0),
                # 2026-02-05 之后停牌
            ]
        )
        ret, days, status = compute_outcome(prices, BUY, HORIZON_DAYS, asof=dt.date(2026, 3, 1))
        assert status == "suspended"
        assert ret == 11.0 / 10.0 - 1
        assert 0 < days < HORIZON_DAYS

    def test_delisted_records_actual_return(self):
        """horizon 末 + 30 天后仍无新价格 → 退市：实记至退市日收益，不记 0。"""
        prices = _prices(
            [
                ("2026-01-05", 10.0),
                ("2026-02-10", 7.5),  # 最后成交日
            ]
        )
        ret, days, status = compute_outcome(prices, BUY, HORIZON_DAYS, asof=dt.date(2026, 5, 1))
        assert status == "delisted"
        assert ret == 7.5 / 10.0 - 1
        assert 0 < days < HORIZON_DAYS

    def test_no_prices_returns_none(self):
        """无任何价格 → ret=None, days=0。"""
        ret, days, status = compute_outcome([], BUY, HORIZON_DAYS)
        assert ret is None
        assert days == 0
        assert status == "no_data"

    def test_no_buy_day_price(self):
        """买入日无收盘（run 完成日非交易日）→ 用其后首个可得收盘。"""
        prices = _prices(
            [
                ("2026-01-06", 10.0),
                ("2026-03-09", 12.0),
            ]
        )
        ret, days, status = compute_outcome(prices, BUY, HORIZON_DAYS, asof=dt.date(2026, 3, 10))
        assert status == "normal"
        assert ret == 12.0 / 10.0 - 1

    def test_only_buy_day_price_within_grace(self):
        """只有买入日一个价格且仍在容忍期 → 冻结，ret=0。"""
        prices = _prices([("2026-01-05", 10.0)])
        ret, days, status = compute_outcome(prices, BUY, HORIZON_DAYS, asof=dt.date(2026, 2, 1))
        assert status == "suspended"
        assert ret == 0.0


class TestHorizons:
    def test_horizons_are_calendar_days(self):
        from screener.outcomes import HORIZONS

        assert HORIZONS == {"1m": 30, "3m": 91, "6m": 182}

    def test_one_month_window_uses_calendar_days(self):
        from screener.outcomes import HORIZONS, compute_outcome

        buy = dt.date(2026, 1, 5)
        end = buy + dt.timedelta(days=HORIZONS["1m"])
        prices = _prices([(buy.isoformat(), 10.0), (end.isoformat(), 12.0)])
        ret, days, status = compute_outcome(
            prices, buy, HORIZONS["1m"], asof=end + dt.timedelta(days=1)
        )
        assert status == "normal"
        assert days == HORIZONS["1m"]
        assert ret == pytest.approx(0.2)


class TestFetchAdjustedDaily:
    """前瞻跟踪读本地后复权价：只取区间内、adjusted_close 非空的行，按日期升序。"""

    async def test_reads_adjusted_close_only(self, test_session):
        from market.models import StockPrice
        from screener.outcomes import fetch_adjusted_daily

        rows = [
            StockPrice(
                ticker="600519", date=dt.date(2026, 1, 5), close=100.0, adjusted_close=300.0
            ),
            StockPrice(ticker="600519", date=dt.date(2026, 1, 6), close=101.0, adjusted_close=None),
            StockPrice(
                ticker="600519", date=dt.date(2026, 1, 7), close=102.0, adjusted_close=306.0
            ),
            StockPrice(
                ticker="600519", date=dt.date(2025, 12, 31), close=99.0, adjusted_close=297.0
            ),
            StockPrice(ticker="000001", date=dt.date(2026, 1, 5), close=10.0, adjusted_close=30.0),
        ]
        test_session.add_all(rows)
        await test_session.flush()

        out = await fetch_adjusted_daily(
            test_session, "600519", dt.date(2026, 1, 1), dt.date(2026, 1, 31)
        )

        assert out == [
            {"date": dt.date(2026, 1, 5), "close": 300.0},
            {"date": dt.date(2026, 1, 7), "close": 306.0},
        ]

    async def test_no_rows_returns_empty(self, test_session):
        from screener.outcomes import fetch_adjusted_daily

        out = await fetch_adjusted_daily(
            test_session, "600519", dt.date(2026, 1, 1), dt.date(2026, 1, 31)
        )

        assert out == []


class TestBackfillOutcomes:
    """定时回填：基准指数只拉一次；批量删插；终态跳过、suspended 重算。"""

    async def test_batched_benchmark_and_recompute(self, test_session, monkeypatch):
        import contextlib
        import uuid

        from sqlalchemy import select

        from screener.models import RunOutcome, ScreenerJudgement, ScreenerRun

        today = dt.date.today()
        finished_all = today - dt.timedelta(days=200)  # 1m/3m/6m 全到期
        finished_1m = today - dt.timedelta(days=40)  # 仅 1m 到期
        finished_none = today - dt.timedelta(days=10)  # 尚未到期

        def _run(finished: dt.date) -> ScreenerRun:
            r = ScreenerRun(
                status="completed",
                criteria_hash="h",
                criteria_text="t",
                finished_at=finished.isoformat(),
            )
            test_session.add(r)
            return r

        run_all = _run(finished_all)
        run_1m = _run(finished_1m)
        run_none = _run(finished_none)
        await test_session.flush()

        def _judge(run: ScreenerRun, ticker: str) -> None:
            test_session.add(
                ScreenerJudgement(
                    run_id=run.id,
                    ticker=ticker,
                    name=ticker,
                    verdict="recommend",
                    recommend=True,
                )
            )

        _judge(run_all, "AAA")
        _judge(run_all, "BBB")
        _judge(run_1m, "CCC")
        _judge(run_none, "DDD")
        # 已有 outcome：AAA 1m 终态跳过；BBB 1m suspended 重算
        test_session.add_all(
            [
                RunOutcome(
                    run_id=run_all.id,
                    ticker="AAA",
                    name="AAA",
                    horizon="1m",
                    days_covered=30,
                    ret=0.1,
                    status="normal",
                    computed_at="keep-me",
                ),
                RunOutcome(
                    run_id=run_all.id,
                    ticker="BBB",
                    name="BBB",
                    horizon="1m",
                    days_covered=5,
                    ret=0.0,
                    status="suspended",
                    computed_at="old",
                ),
            ]
        )
        await test_session.flush()

        bench_calls: list[tuple[dt.date, dt.date]] = []

        async def fake_bench(start: dt.date, end: dt.date):
            bench_calls.append((start, end))
            return [{"date": start, "close": 100.0}, {"date": end, "close": 110.0}]

        price_calls: list[str] = []

        async def fake_prices(db, ticker: str, start: dt.date, end: dt.date):
            price_calls.append(ticker)
            return [
                {"date": start + dt.timedelta(days=7), "close": 10.0},
                {"date": end, "close": 12.0},
            ]

        @contextlib.asynccontextmanager
        async def _test_managed_session():
            yield test_session
            await test_session.commit()

        monkeypatch.setattr("core.database.managed_session", _test_managed_session)
        monkeypatch.setattr("screener.backtest_data.fetch_index_daily", fake_bench)
        monkeypatch.setattr("screener.outcomes.fetch_adjusted_daily", fake_prices)

        from screener.outcomes import backfill_outcomes

        result = await backfill_outcomes()

        # 基准一次拉够最早 finished → today
        assert bench_calls == [(finished_all, today)]
        # 每票每个 run 只读一次价；未到期 run 不触发
        assert sorted(price_calls) == ["AAA", "BBB", "CCC"]
        # AAA: 3 个 horizon - 1m 终态 = 2；BBB: 3 个全算；CCC: 1m = 1 → 共 6
        assert result["computed"] == 6
        assert result["per_run"][str(run_all.id)[:8]] == 5
        assert result["per_run"][str(run_1m.id)[:8]] == 1
        assert str(run_none.id)[:8] not in result["per_run"]

        rows = (
            (await test_session.execute(select(RunOutcome).where(RunOutcome.run_id == run_all.id)))
            .scalars()
            .all()
        )
        by_key = {(r.ticker, r.horizon): r for r in rows}
        assert len(rows) == 6  # AAA 3 + BBB 3，无重复行
        assert by_key[("AAA", "1m")].computed_at == "keep-me"  # 终态未重算
        assert by_key[("BBB", "1m")].status == "normal"  # suspended 重算覆盖
        assert by_key[("BBB", "1m")].days_covered == 30
        assert by_key[("BBB", "1m")].computed_at != "old"

        all_rows = (await test_session.execute(select(RunOutcome))).scalars().all()
        assert len(all_rows) == 7  # + CCC 1m
        assert any(r.run_id == run_1m.id and r.ticker == "CCC" for r in all_rows)
        assert uuid.UUID(str(run_1m.id))  # 防未使用导入告警

    async def test_no_recommend_judgements_skips_benchmark(self, test_session, monkeypatch):
        import contextlib

        from screener.models import ScreenerJudgement, ScreenerRun

        today = dt.date.today()
        run = ScreenerRun(
            status="completed",
            criteria_hash="h",
            criteria_text="t",
            finished_at=(today - dt.timedelta(days=200)).isoformat(),
        )
        test_session.add(run)
        await test_session.flush()
        test_session.add(
            ScreenerJudgement(
                run_id=run.id, ticker="AAA", name="AAA", verdict="reject", recommend=False
            )
        )
        await test_session.flush()

        async def fail_bench(start: dt.date, end: dt.date):
            raise AssertionError("无推荐判定时不应拉基准指数")

        @contextlib.asynccontextmanager
        async def _test_managed_session():
            yield test_session
            await test_session.commit()

        monkeypatch.setattr("core.database.managed_session", _test_managed_session)
        monkeypatch.setattr("screener.backtest_data.fetch_index_daily", fail_bench)
        monkeypatch.setattr("screener.outcomes.fetch_adjusted_daily", fail_bench)

        from screener.outcomes import backfill_outcomes

        result = await backfill_outcomes()
        assert result == {"computed": 0, "per_run": {}}
