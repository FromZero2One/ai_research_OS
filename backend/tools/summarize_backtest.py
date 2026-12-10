"""生死表汇总：读取 backtest-*-<tag>-*.json，输出 8 预设 × 多窗口对照表。

用法（cd backend）：
    .venv\\Scripts\\python tools\\summarize_backtest.py --tag v6main
    .venv\\Scripts\\python tools\\summarize_backtest.py --tag v6main --tag v6w2015 --tag v6w2018
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

REPORT_DIR = Path(__file__).resolve().parent.parent / "screener" / "reports"

ORDER = [
    "深度价值", "金融价值", "银行价值", "保险价值",
    "核心资产", "高成长", "质量价值 GARP", "周期反转",
]


def load_reports(tags: list[str]) -> dict[str, dict[str, dict]]:
    """{tag: {preset_name: report_dict}}"""
    out: dict[str, dict[str, dict]] = {}
    for tag in tags:
        out[tag] = {}
        for f in REPORT_DIR.glob(f"backtest-*-{tag}-*.json"):
            data = json.loads(f.read_text(encoding="utf-8-sig"))
            name = data.get("preset_name") or f.stem
            out[tag][name] = data
    return out


def fmt_pct(v) -> str:
    if v is None:
        return "-"
    return f"{v:+.2%}"


def main(tags: list[str]) -> None:
    reports = load_reports(tags)
    lines: list[str] = []
    lines.append("# v6 回测生死表\n")

    for tag in tags:
        rs = reports.get(tag, {})
        if not rs:
            lines.append(f"## 窗口 {tag}：无报告\n")
            continue
        lines.append(f"## 窗口 {tag}")
        lines.append("")
        lines.append("| 预设 | 区间 | CAGR | 基准CAGR | 超额 | Sharpe | 最大回撤 | 胜率 | 期数 |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for name in ORDER:
            r = rs.get(name)
            if r is None:
                continue
            s = r.get("summary", {})
            period = f"{r.get('start', '?')} ~ {r.get('end', '?')}"
            lines.append(
                f"| {name} | {period} | {fmt_pct(s.get('cagr'))} "
                f"| {fmt_pct(s.get('bench_cagr'))} | {fmt_pct(s.get('excess_cagr'))} "
                f"| {s.get('sharpe', '-')} | {fmt_pct(s.get('max_drawdown'))} "
                f"| {fmt_pct(s.get('win_rate'))} | {s.get('periods_count', '-')} |"
            )
        lines.append("")

    # 跨窗口对照：超额方向一致性
    lines.append("## 跨窗口超额对照")
    lines.append("")
    lines.append("| 预设 | " + " | ".join(tags) + " | 一致性 |")
    lines.append("|---|" + "---|" * (len(tags) + 1))
    for name in ORDER:
        signs = []
        for tag in tags:
            r = reports.get(tag, {}).get(name)
            s = (r or {}).get("summary", {})
            ex = s.get("excess_cagr")
            signs.append("正" if (ex or 0) > 0 else "负" if (ex or 0) < 0 else "-")
        consistent = "✅ 一致" if len(set(signs)) <= 1 else "⚠️ 翻转"
        lines.append(f"| {name} | " + " | ".join(signs) + f" | {consistent} |")
    lines.append("")

    text = "\n".join(lines)
    print(text)
    out_path = REPORT_DIR / f"summary-{'-'.join(tags)}.md"
    out_path.write_text(text, encoding="utf-8")
    print(f"\n已写: {out_path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", action="append", required=True)
    a = ap.parse_args()
    main(a.tag)
