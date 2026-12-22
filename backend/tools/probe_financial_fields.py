"""WP-A 探测：扣非净利润与归母净资产字段可得性（只读，不写任何库）。

用法（cd backend）：
    .venv\\Scripts\\python tools\\probe_financial_fields.py
    .venv\\Scripts\\python tools\\probe_financial_fields.py --date 20241231

背景（方案 Q11）：
- 当前 PE/ROE/成长全建立在归母净利润上，无非经常性损益口径；
- parse_zcfz_row 的 PB 分母取 stock_zcfz_em 的「股东权益合计」，含少数股东权益与
  其他权益工具（永续债），而市值是归母口径 → 建筑/地产/发永续债的银行系统性显便宜。

探测项：
  F1 stock_yjbb_em 全列名 + 扣非类字段命中与非空覆盖率
  F2 stock_zcfz_em 全列名 + 归母权益类字段命中与非空覆盖率
  F3 逐票三表兜底（stock_balance_sheet_by_report_em）能否拿归母权益与少数股东权益
  F4 红旗链路数据源回归（商誉 / 质押）

akshare 一律走 market.akshare_executor.run_akshare 子进程通道；报告期经 AKSHARE_DATE 传入。
结论落 docs/archive/plan/2026-12-14-backtest-validity-probe.md，脚本只打印。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.proxy_cleanup import clean_proxy_env  # noqa: E402

clean_proxy_env()

from market.akshare_executor import run_akshare  # noqa: E402

MARK = "__R__:"

DEDUCT_KEYS = ("扣非", "扣除非经常性损益", "非经常性损益")
PARENT_KEYS = ("归属于母公司", "归属母公司", "母公司股东权益", "股东权益", "少数股东权益")

_MARKET_CODE = (
    "import os, json\n"
    "import akshare as ak\n"
    "date = os.environ['AKSHARE_DATE']\n"
    "KEYS = json.loads(os.environ['AKSHARE_KEYS'])\n"
    "out = {}\n"
    "tries = [('yjbb', ak.stock_yjbb_em), ('zcfz', ak.stock_zcfz_em)]\n"
    "for name, fn in tries:\n"
    "    try:\n"
    "        df = fn(date=date)\n"
    "    except Exception as e:\n"
    "        out[name] = {'err': str(e)[:180]}\n"
    "        continue\n"
    "    hits = {}\n"
    "    for col in df.columns:\n"
    "        if any(k in str(col) for k in KEYS.get(name, [])):\n"
    "            s = df[col]\n"
    "            vals = [v for v in s.head(80).tolist()\n"
    "                    if v is not None and str(v) not in ('', '-', 'nan', 'NaN')]\n"
    "            hits[str(col)] = {'notnull': int(s.notna().sum()), 'samples': vals[:3]}\n"
    "    out[name] = {'n': len(df), 'cols': list(df.columns), 'hits': hits}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)

_SINGLE_CODE = (
    "import os, json\n"
    "import akshare as ak\n"
    "sym = os.environ['AKSHARE_TICKER']\n"
    "keys = json.loads(os.environ['AKSHARE_KEYS'])['single']\n"
    "out = {}\n"
    "try:\n"
    "    df = ak.stock_balance_sheet_by_report_em(symbol=sym)\n"
    "    cols = [c for c in df.columns if any(k in str(c) for k in keys)]\n"
    "    row = df.iloc[0].to_dict() if len(df) else {}\n"
    "    out = {\n"
    "        'n': len(df),\n"
    "        'report': str(row.get('REPORT_DATE')),\n"
    "        'matched': {c: row.get(c) for c in cols},\n"
    "    }\n"
    "except Exception as e:\n"
    "    out = {'err': str(e)[:200]}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)

_RED_FLAG_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {}\n"
    "try:\n"
    "    df = ak.stock_sy_em()\n"
    "    out['stock_sy_em'] = {'n': len(df), 'cols': list(df.columns)[:10]}\n"
    "except Exception as e:\n"
    "    out['stock_sy_em'] = {'err': str(e)[:160]}\n"
    "try:\n"
    "    df = ak.stock_gpzy_pledge_ratio_em(date='20261211')\n"
    "    out['pledge'] = {'n': len(df), 'cols': list(df.columns)[:8]}\n"
    "except Exception as e:\n"
    "    out['pledge'] = {'err': str(e)[:160]}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)


def _run_child(code: str, env_args: dict[str, str] | None = None, timeout: int = 300) -> dict:
    raw = run_akshare(code, env_args, timeout)
    if raw is None:
        return {"err": "子进程无输出（AKSHARE_MCP_DIR 未配置或 uv 不可用）"}
    line = next((x for x in raw.splitlines() if x.startswith(MARK)), None)
    if line is None:
        return {"err": f"无结果标记，输出尾段={raw[-200:]!r}"}
    try:
        return json.loads(line.removeprefix(MARK))
    except json.JSONDecodeError as e:
        return {"err": f"JSON 解析失败: {e}"}


def _print_market(payload: dict) -> None:
    for name in ("yjbb", "zcfz"):
        info = payload.get(name, {})
        print(f"\n### F{'1' if name == 'yjbb' else '2'} {name}")
        if "err" in info:
            print(f"  不可用: {info['err']}")
            continue
        print(f"  行数={info['n']} 列数={len(info['cols'])}")
        print(f"  全部列名={info['cols']}")
        if not info["hits"]:
            print("  关键字未命中任何列 → 该接口拿不到目标字段")
            continue
        for col, meta in info["hits"].items():
            print(f"  命中「{col}」 非空={meta['notnull']}/{info['n']} 样例={meta['samples']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20241231", help="报告期 YYYYMMDD")
    ap.add_argument("--skip-single", action="store_true", help="跳过逐票三表（较慢）")
    args = ap.parse_args()

    keys = {"yjbb": list(DEDUCT_KEYS), "zcfz": list(PARENT_KEYS), "single": list(PARENT_KEYS)}
    env = {"DATE": args.date, "KEYS": json.dumps(keys, ensure_ascii=False)}
    _print_market(_run_child(_MARKET_CODE, env))

    if not args.skip_single:
        # 中国建筑：少数股东权益与永续债占比都高，最能暴露归母/合计口径差
        child_env = {
            "TICKER": "SH601668",
            "KEYS": json.dumps(keys, ensure_ascii=False),
        }
        os.environ.pop("AKSHARE_TICKER", None)
        print("\n### F3 逐票三表 stock_balance_sheet_by_report_em(SH601668)")
        print("  " + json.dumps(_run_child(_SINGLE_CODE, child_env), ensure_ascii=False)[:1200])

    print("\n### F4 红旗链路数据源回归（商誉 / 质押）")
    print("  " + json.dumps(_run_child(_RED_FLAG_CODE), ensure_ascii=False)[:900])


if __name__ == "__main__":
    main()
