"""离线重算 v6 回测 JSON 的年化口径（只读 JSON，不连库、不重跑数据）。

用法（cd backend）：
    .venv\\Scripts\\python tools\\recompute_v6_annualized.py --tag v6main
    .venv\\Scripts\\python tools\\recompute_v6_annualized.py --tag v6main --tag v6w2015

用途：WP-B 改的是统计口径（Q3 年化、Q4 基准冻结、Q10 成本），这条对照表可以在
几秒内量化「只修年化」带来的变化，不必等 WP-C 重灌数据后重跑。

口径边界（重要）：
- 旧 JSON 的 yearly 只有 rebalance_date/return/bench，**没有 sell_date**，
  末期卖出日按报告窗口终点 end 近似；同时给出「末期按中位持有天数」的敏感性区间。
- 旧 JSON 里空仓期的 bench 已被写成 0（Q4），本脚本照原样读取，因此
  **基准侧只反映了年化修正，没有反映基准冻结修正**；两项叠加的真实数字要等 WP-F 重跑。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screener import backtest  # noqa: E402

REPORT_DIR = Path(__file__).resolve().parent.parent / "screener" / "reports"
ORDER = [
    "深度价值",
    "金融价值",
    "银行价值",
    "保险价值",
    "核心资产",
    "高成长",
    "质量价值 GARP",
    "周期反转",
]


def _load(reports_dir: Path, tag: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in reports_dir.glob(f"backtest-*-{tag}-*.json"):
        data = json.loads(f.read_text(encoding="utf-8-sig"))
        out[data.get("preset_name") or f.stem] = data
    return out


def _rebuild(result: dict, last_period_days: int | None = None) -> list[dict]:
    """旧 JSON 的 yearly → 新口径的 periods（末期卖出日按 end 或指定天数近似）。"""
    yearly = result["yearly"]
    end = dt.date.fromisoformat(result["end"])
    periods: list[dict] = []
    for i, y in enumerate(yearly):
        buy = dt.date.fromisoformat(y["rebalance_date"])
        if i + 1 < len(yearly):
            sell = dt.date.fromisoformat(yearly[i + 1]["rebalance_date"])
        elif last_period_days is not None:
            sell = buy + dt.timedelta(days=last_period_days)
        else:
            sell = end
        if sell <= buy:  # 窗口终点早于末期调仓日：退化处理，跳过末期
            continue
        periods.append(
            backtest.build_period_result(
                buy,
                sell,
                period_return=float(y["return"]),
                bench_return=float(y["bench"]),
                holdings=y.get("holdings") or [],
                empty=(float(y["return"]) == 0.0 and float(y["bench"]) == 0.0),
            )
        )
    return periods


def _median_last_days(reports: dict[str, dict]) -> int:
    gaps: list[int] = []
    for result in reports.values():
        for period in _rebuild(result):
            gaps.append(period["period_days"])
    return int(statistics.median(gaps)) if gaps else 120


def main(tags: list[str]) -> None:
    for tag in tags:
        reports = _load(REPORT_DIR, tag)
        if not reports:
            print(f"## 窗口 {tag}：无报告")
            continue
        median_days = _median_last_days(reports)
        print(f"\n## 窗口 {tag}（末期卖出日按窗口终点近似，敏感性按中位持有 {median_days} 天）\n")
        print("| 预设 | 期数 | 冻结期 | 旧CAGR | 新CAGR | 旧基准 | 新基准 | 旧超额 | 新超额 |")
        print("|---|---|---|---|---|---|---|---|---|")
        names = [n for n in ORDER if n in reports] + [n for n in reports if n not in ORDER]
        for name in names:
            result = reports[name]
            old = result["summary"]
            stats = backtest.compute_nav_and_stats(_rebuild(result))
            alt = backtest.compute_nav_and_stats(_rebuild(result, last_period_days=median_days))
            frozen = stats["empty_periods"]
            print(
                f"| {name} | {stats['periods_count']} | {frozen} "
                f"| {old.get('cagr', 0.0):+.2%} | {stats['cagr']:+.2%} "
                f"| {old.get('bench_cagr', 0.0):+.2%} | {stats['bench_cagr']:+.2%} "
                f"| {old.get('excess_cagr', 0.0):+.2%} | {stats['excess_cagr']:+.2%} "
                f"| (末期改按中位: {alt['cagr']:+.2%}) |"
            )
        bench = {backtest.compute_nav_and_stats(_rebuild(reports[n]))["bench_cagr"] for n in names}
        print(f"\n- 新基准 CAGR 取值集合（仍含 Q4 冻结误差，故不会完全一致）：{bench}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", action="append", required=True)
    main(ap.parse_args().tag)
