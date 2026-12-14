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
    "深度价值",
    "金融价值",
    "银行价值",
    "保险价值",
    "核心资产",
    "高成长",
    "质量价值 GARP",
    "周期反转",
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
    """带符号百分比：CAGR / 超额 / 回撤要看方向。"""
    if v is None:
        return "-"
    return f"{v:+.2%}"


def fmt_ratio(v) -> str:
    """无符号百分比：胜率这类 0~1 的比率，加正号没有信息量。"""
    if v is None:
        return "-"
    return f"{v:.2%}"


def fmt_num(v, digits: int = 2) -> str:
    """统一小数位——旧版直接打印原始 float，表里出现 0.7821639221101716。"""
    if v is None:
        return "-"
    return f"{v:.{digits}f}"


def main(tags: list[str]) -> None:
    reports = load_reports(tags)
    lines: list[str] = []
    lines.append(f"# 回测生死表：{' + '.join(tags)}\n")

    for tag in tags:
        rs = reports.get(tag, {})
        if not rs:
            lines.append(f"## 窗口 {tag}：无报告\n")
            continue
        lines.append(f"## 窗口 {tag}")
        lines.append("")
        lines.append(
            "| 预设 | 区间 | CAGR | 基准CAGR | 超额 | Sharpe | 最大回撤 | 胜率 | 期数 | 期/年 |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for name in ORDER:
            r = rs.get(name)
            if r is None:
                continue
            s = r.get("summary", {})
            period = f"{r.get('start', '?')} ~ {r.get('end', '?')}"
            lines.append(
                f"| {name} | {period} | {fmt_pct(s.get('cagr'))} "
                f"| {fmt_pct(s.get('bench_cagr'))} | {fmt_pct(s.get('excess_cagr'))} "
                f"| {fmt_num(s.get('sharpe'))} | {fmt_pct(s.get('max_drawdown'))} "
                f"| {fmt_ratio(s.get('win_rate'))} | {s.get('periods_count', '-')} "
                f"| {fmt_num(s.get('rebalance_per_year'))} |"
            )
        lines.append("")
        # 年化口径与往返成本随表展示：同一张表里新旧口径数字差异极大，不标注必被误读
        meta = next(iter(rs.values()), {}).get("meta", {})
        if meta:
            lines.append(
                f"> 年化口径：{meta.get('annualization', '旧报告未记录（按季度写死，已废弃）')}；"
                f"一次往返成本 {meta.get('total_cost_roundtrip', '-')}；"
                f"实际区间 {meta.get('years', '-')} 年"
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
