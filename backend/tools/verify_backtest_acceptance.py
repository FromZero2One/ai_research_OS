"""WP-F 回测验收脚本（只读）：按设计文档验收门槛 1–5 校验指定 tag 的报告。

用法（cd backend）：
    .venv\\Scripts\\python tools\\verify_backtest_acceptance.py
    .venv\\Scripts\\python tools\\verify_backtest_acceptance.py --tag v8main \\
        --tag v8w2015 --tag v8w2018

门槛：
1. market.stock_prices 中 close <= 0 行数 = 0；
2. 同一窗口八套预设的 bench_cagr 完全一致；
3. 报告 CAGR 与按实际天数手算一致（误差 ±0.1pp）；
4. 单只持仓单期收益绝对值 > 60% 的样本清零或逐条可解释（信息项，列出清单）；
5. 按月平均候选数落差 < 3 倍（列出按月候选数/持仓数表）。

任一硬门槛（1/2/3/5）不通过 → 退出码 1。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

REPORT_DIR = Path(__file__).resolve().parent.parent / "screener" / "reports"
DEFAULT_TAGS = ["v8main", "v8w2015", "v8w2018"]
EXPECTED_PRESETS = 8
CAGR_TOL_PP = 0.1
BIG_HOLDING_RETURN = 0.60
MONTHLY_CANDIDATE_RATIO_LIMIT = 3.0
_DAYS_PER_YEAR = 365.25


def load_reports(tags: list[str], report_dir: Path = REPORT_DIR) -> dict[str, dict[str, dict]]:
    """{tag: {preset_name: report_dict}}；同一 tag 多份同预设文件取最后一份。"""
    out: dict[str, dict[str, dict]] = {}
    for tag in tags:
        reports: dict[str, dict] = {}
        for path in sorted(report_dir.glob(f"backtest-*-{tag}-*.json")):
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            name = data.get("preset_name") or path.stem
            reports[name] = data
        out[tag] = reports
    return out


def cagr_error_pp(report: dict) -> float:
    """手算 CAGR 与报告 CAGR 的误差（百分点）。

    独立按 `total_return` 与 `total_days` 重算，不调用回测模块的年化函数；
    同时核对 yearly 收益连乘与各期 period_days 和是否与 summary 自洽。
    """
    s = report["summary"]
    nav = 1.0 + float(s["total_return"])
    days = float(s["total_days"])
    manual = nav ** (_DAYS_PER_YEAR / days) - 1.0 if nav > 0 and days > 0 else 0.0
    return abs(manual - float(s["cagr"])) * 100.0


def report_consistency_errors(report: dict) -> list[str]:
    """报告内部自洽性检查：yearly 收益连乘、period_days 与日期一致、总天数一致。"""
    errs: list[str] = []
    s = report["summary"]
    yearly = report.get("yearly") or []
    nav = 1.0
    total_days = 0
    for row in yearly:
        nav *= 1.0 + float(row["return"])
        total_days += int(row["period_days"])
        buy = dt.date.fromisoformat(str(row["rebalance_date"]))
        sell = dt.date.fromisoformat(str(row["sell_date"]))
        if (sell - buy).days != int(row["period_days"]):
            errs.append(f"period_days 与日期不一致：{row['rebalance_date']}~{row['sell_date']}")
    if abs((nav - 1.0) - float(s["total_return"])) > 1e-9:
        errs.append(f"yearly 连乘总收益 {nav - 1.0:.6%} != summary {s['total_return']:.6%}")
    if total_days != int(round(float(s["total_days"]))):
        errs.append(f"yearly period_days 之和 {total_days} != summary {s['total_days']}")
    return errs


def big_holdings(report: dict, threshold: float = BIG_HOLDING_RETURN) -> list[dict]:
    """单只持仓单期收益绝对值 > threshold 的样本清单（门槛 4）。"""
    out: list[dict] = []
    for row in report.get("yearly") or []:
        for h in row.get("holdings") or []:
            ret = h.get("return")
            if ret is None or h.get("suspended"):
                continue
            if abs(float(ret)) > threshold:
                out.append(
                    {
                        "preset": report.get("preset_name"),
                        "rebalance_date": row.get("rebalance_date"),
                        "sell_date": row.get("sell_date"),
                        "ticker": h.get("ticker"),
                        "buy": h.get("buy"),
                        "sell": h.get("sell"),
                        "return": float(ret),
                    }
                )
    return out


def monthly_candidate_stats(report: dict) -> dict[int, dict[str, float]]:
    """按月（调仓日所在月）分组：平均候选数 / 平均持仓数 / 期数。"""
    grouped: dict[int, list[dict]] = defaultdict(list)
    for row in report.get("yearly") or []:
        month = dt.date.fromisoformat(str(row["rebalance_date"])).month
        grouped[month].append(row)
    out: dict[int, dict[str, float]] = {}
    for month, rows in sorted(grouped.items()):
        cands = [int(r["candidate_count"]) for r in rows if r.get("candidate_count") is not None]
        holds = [len(r.get("holdings") or []) for r in rows]
        out[month] = {
            "periods": len(rows),
            "avg_candidates": sum(cands) / len(cands) if cands else float("nan"),
            "avg_holdings": sum(holds) / len(holds),
        }
    return out


def candidate_ratio(stats: dict[int, dict[str, float]]) -> float:
    """最大/最小月均候选数倍差；任一月均值为 0 或缺失 → inf（不满足 <3 倍）。"""
    values = [v["avg_candidates"] for v in stats.values()]
    if not values or any(v != v for v in values):  # NaN 表示报告缺 candidate_count
        return float("inf")
    lo, hi = min(values), max(values)
    if lo <= 0:
        return float("inf")
    return hi / lo


async def count_nonpositive_closes() -> int:
    """门槛 1：market.stock_prices 中 close <= 0 的行数（只读）。"""
    from sqlalchemy import text

    from core.database import managed_session

    async with managed_session() as db:
        return int(
            (
                await db.execute(text("SELECT count(*) FROM market.stock_prices WHERE close <= 0"))
            ).scalar_one()
        )


def evaluate(reports: dict[str, dict[str, dict]]) -> dict:
    """对已加载报告执行门槛 2–5 的判定，返回结构化结果（不访问 DB）。"""
    result: dict = {"gate2": [], "gate3": [], "gate4": [], "gate5": []}
    for tag, per_tag in reports.items():
        names = sorted(per_tag)
        if len(names) != EXPECTED_PRESETS:
            result["gate2"].append(
                {
                    "tag": tag,
                    "ok": False,
                    "detail": f"预设数 {len(names)} != {EXPECTED_PRESETS}：{names}",
                }
            )
        if names:
            values = {n: float(per_tag[n]["summary"]["bench_cagr"]) for n in names}
            spread = max(values.values()) - min(values.values())
            result["gate2"].append(
                {
                    "tag": tag,
                    "ok": spread == 0.0 and len(names) == EXPECTED_PRESETS,
                    "detail": f"bench_cagr 极差 {spread:.12g}（{len(names)} 套预设）",
                }
            )
        for name in names:
            rep = per_tag[name]
            err_pp = cagr_error_pp(rep)
            consistency = report_consistency_errors(rep)
            ok = err_pp <= CAGR_TOL_PP and not consistency
            result["gate3"].append(
                {
                    "tag": tag,
                    "preset": name,
                    "ok": ok,
                    "err_pp": err_pp,
                    "errors": consistency,
                }
            )
            result["gate4"].extend({"tag": tag, **s} for s in big_holdings(rep))
            stats = monthly_candidate_stats(rep)
            ratio = candidate_ratio(stats)
            hold_ratio = _holding_ratio(stats)
            result["gate5"].append(
                {
                    "tag": tag,
                    "preset": name,
                    "ok": ratio < MONTHLY_CANDIDATE_RATIO_LIMIT,
                    "ratio": ratio,
                    "holding_ratio": hold_ratio,
                    "stats": stats,
                }
            )
    return result


def _holding_ratio(stats: dict[int, dict[str, float]]) -> float:
    values = [v["avg_holdings"] for v in stats.values()]
    if not values:
        return float("inf")
    lo, hi = min(values), max(values)
    if lo <= 0:
        return float("inf")
    return hi / lo


def _fmt_ratio(value: float) -> str:
    return "inf" if value == float("inf") else f"{value:.2f}"


def print_report(close_violations: int, reports: dict[str, dict[str, dict]], res: dict) -> bool:
    hard_ok = True
    print("== 门槛 1：market.stock_prices close <= 0 行数 = 0 ==")
    g1 = close_violations == 0
    hard_ok &= g1
    print(f"[{'PASS' if g1 else 'FAIL'}] close <= 0 行数 = {close_violations}")

    print("\n== 门槛 2：同窗口八套预设 bench_cagr 完全一致 ==")
    for item in res["gate2"]:
        hard_ok &= item["ok"]
        print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['tag']}: {item['detail']}")

    print("\n== 门槛 3：CAGR 与实际天数手算一致（±0.1pp） ==")
    g3_ok = all(x["ok"] for x in res["gate3"]) and bool(res["gate3"])
    hard_ok &= g3_ok
    worst = max((x["err_pp"] for x in res["gate3"]), default=0.0)
    print(f"[{'PASS' if g3_ok else 'FAIL'}] {len(res['gate3'])} 份报告，最大误差 {worst:.4f}pp")
    for item in res["gate3"]:
        if not item["ok"]:
            print(
                f"  FAIL {item['tag']} / {item['preset']}: err={item['err_pp']:.4f}pp "
                f"{item['errors']}"
            )

    print("\n== 门槛 4：单持仓单期 |return| > 60% 样本（需清零或逐条解释） ==")
    g4 = res["gate4"]
    print(f"[{'INFO' if g4 else 'PASS'}] 样本数 = {len(g4)}")
    for s in g4:
        print(
            f"  {s['tag']} / {s['preset']} / {s['rebalance_date']}~{s['sell_date']} "
            f"/ {s['ticker']} buy={s['buy']} sell={s['sell']} ret={s['return']:+.2%}"
        )

    print("\n== 门槛 5：按月平均候选数落差 < 3 倍 ==")
    g5_ok = all(x["ok"] for x in res["gate5"]) and bool(res["gate5"])
    hard_ok &= g5_ok
    for item in res["gate5"]:
        months = " | ".join(
            f"{m}月 候选{st['avg_candidates']:.1f}/持仓{st['avg_holdings']:.1f}({st['periods']}期)"
            for m, st in item["stats"].items()
        )
        mark = "PASS" if item["ok"] else "FAIL"
        print(
            f"[{mark}] {item['tag']} / {item['preset']}: 候选倍差={_fmt_ratio(item['ratio'])} "
            f"持仓倍差={_fmt_ratio(item['holding_ratio'])} | {months}"
        )
    print(f"\n门槛 5 汇总：[{'PASS' if g5_ok else 'FAIL'}]")
    print(f"\n硬门槛（1/2/3/5）汇总：[{'PASS' if hard_ok else 'FAIL'}]")
    return hard_ok


def main() -> int:
    ap = argparse.ArgumentParser(description="WP-F 回测验收门槛 1–5 校验（只读）")
    ap.add_argument("--tag", action="append", default=None, help="报告 tag，可多次指定")
    ap.add_argument("--report-dir", type=str, default=str(REPORT_DIR))
    args = ap.parse_args()
    tags = args.tag or DEFAULT_TAGS
    reports = load_reports(tags, Path(args.report_dir))
    missing = [t for t in tags if not reports.get(t)]
    if missing:
        print(f"[FAIL] 缺少报告 tag：{missing}（目录 {args.report_dir}）")
        return 1
    violations = asyncio.run(count_nonpositive_closes())
    res = evaluate(reports)
    ok = print_report(violations, reports, res)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
