"""WP-A 探测：日线复权口径与可用替代源（只读，不写任何库）。

用法（cd backend）：
    .venv\\Scripts\\python tools\\probe_price_adjust_base.py             # 外部库 + akshare 全跑
    .venv\\Scripts\\python tools\\probe_price_adjust_base.py --skip-mysql  # 只跑 akshare 侧
    .venv\\Scripts\\python tools\\probe_price_adjust_base.py --skip-ak     # 只跑外部库

背景：v6 回测用外部库 adjust='qfq' 取价，产物里出现负收盘价与 +1530% 单期收益。
探测项：
  P1 外部库 adjust 有哪些取值、样本票各行数与区间
  P2 样本票检查日收盘价 + 逐年均价（与真实价对照判复权方式）
  P3 外部库 stock_value_entity 股本历史覆盖（能否按日取历史总股本）
  P4 akshare 东财三口径（''/qfq/hfq）检查日价 → 不复权真实价基准
  P5 新浪日线是否自带 outstanding_share（历史流通股本替代源）与复权因子序列
  P6 腾讯 qfq（run_outcomes 口径）是否乘法
  P7 基准总收益/全收益指数候选源可用性

akshare 一律走 market.akshare_executor.run_akshare 子进程通道（backend venv 不装 akshare）。
结论由人工落档 docs/archive/plan/2026-12-14-backtest-validity-probe.md，脚本只打印。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.proxy_cleanup import clean_proxy_env  # noqa: E402

clean_proxy_env()

from core.config import settings  # noqa: E402
from market.akshare_executor import run_akshare  # noqa: E402
from screener.backtest_data import (  # noqa: E402
    _parse_db,
    _parse_host,
    _parse_password,
    _parse_port,
    _parse_user,
)

SAMPLE = ["601398", "601288", "601166", "601318", "600519", "300750"]
CHECK_DATES = [dt.date(2011, 5, 3), dt.date(2014, 11, 3), dt.date(2015, 5, 4)]
CHECK_ISO = tuple(d.isoformat() for d in CHECK_DATES)
START, END = dt.date(2010, 1, 1), dt.date(2026, 12, 11)
PRICE_TABLE = "akshare.stock_history_daily_info_entity"
VALUE_TABLE = "akshare.stock_value_entity"
MARK = "__R__:"

# ── akshare 子进程代码（ticker/日期全部写死为常量，不拼接外部输入）──────────

_EM_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {}\n"
    "for tag, adj in (('raw', ''), ('qfq', 'qfq'), ('hfq', 'hfq')):\n"
    "    try:\n"
    "        df = ak.stock_zh_a_hist(symbol='601288', period='daily',\n"
    "                                start_date='20100101', end_date='20261211', adjust=adj)\n"
    "        dates = [str(x)[:10] for x in df['日期']]\n"
    "        picks = {d: float(df.loc[i, '收盘']) for i, d in enumerate(dates)\n"
    "                 if d in ('2011-05-03', '2014-11-03', '2015-05-04')}\n"
    "        out[tag] = {'n': len(df), 'first': dates[0], 'last': dates[-1], 'picks': picks}\n"
    "    except Exception as e:\n"
    "        out[tag] = {'err': str(e)[:180]}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)

_SINA_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {}\n"
    "try:\n"
    "    df = ak.stock_zh_a_daily(symbol='sh601288', start_date='20100101',\n"
    "                             end_date='20261211', adjust='')\n"
    "    out['cols'] = list(df.columns)\n"
    "    out['n'] = len(df)\n"
    "    d = df.copy()\n"
    "    d['date'] = d['date'].astype(str).str[:10]\n"
    "    pick = d[d['date'].isin(['2011-05-03', '2014-11-03', '2015-05-04'])]\n"
    "    out['picks'] = {r['date']: float(r['close']) for _, r in pick.iterrows()}\n"
    "    if 'outstanding_share' in d.columns:\n"
    "        out['share_picks'] = {\n"
    "            r['date']: float(r['outstanding_share']) for _, r in pick.iterrows()\n"
    "        }\n"
    "        s = d['outstanding_share'].astype(float)\n"
    "        out['share_min'] = float(s.min())\n"
    "        out['share_max'] = float(s.max())\n"
    "except Exception as e:\n"
    "    out['err'] = str(e)[:180]\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)

_SHARE_CHECK_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {}\n"
    "for sym in ('sh600519', 'sz300750', 'sh601398'):\n"
    "    try:\n"
    "        df = ak.stock_zh_a_daily(symbol=sym, start_date='20100101',\n"
    "                                 end_date='20261211', adjust='')\n"
    "        d = df.copy()\n"
    "        d['date'] = d['date'].astype(str).str[:10]\n"
    "        row = d[d['date'] == '2015-05-04']\n"
    "        if not len(row):\n"
    "            row = d.iloc[-1:]\n"
    "        r = row.iloc[0]\n"
    "        os_ = r['outstanding_share']\n"
    "        share = float(os_) if os_ == os_ else None\n"
    "        vol = float(r['volume'])\n"
    "        tr = float(r['turnover']) if r['turnover'] == r['turnover'] else None\n"
    "        out[sym] = {'date': r['date'], 'close': float(r['close']),\n"
    "                    'outstanding_share': share, 'volume': vol, 'turnover': tr,\n"
    "                    'share_from_vol_over_turnover': (vol / tr if tr else None)}\n"
    "    except Exception as e:\n"
    "        out[sym] = {'err': str(e)[:160]}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)
_FACTOR_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {}\n"
    "for tag, adj in (('qfq_factor', 'qfq-factor'), ('hfq_factor', 'hfq-factor')):\n"
    "    try:\n"
    "        df = ak.stock_zh_a_daily(symbol='sh601288', start_date='20100101',\n"
    "                                 end_date='20261211', adjust=adj)\n"
    "        out[tag] = {'n': len(df), 'cols': list(df.columns)[:6],\n"
    "                    'head': df.head(2).to_dict('records'),\n"
    "                    'tail': df.tail(2).to_dict('records')}\n"
    "    except Exception as e:\n"
    "        out[tag] = {'err': str(e)[:180]}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)

_TX_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {}\n"
    "try:\n"
    "    df = ak.stock_zh_a_hist_tx(symbol='sh601288', start_date='20100101',\n"
    "                               end_date='20261211', adjust='qfq')\n"
    "    closes = [float(c) for c in df['close'] if c == c]\n"
    "    d = df.copy()\n"
    "    d['date'] = d['date'].astype(str).str[:10]\n"
    "    pick = d[d['date'].isin(['2011-05-03', '2014-11-03', '2015-05-04'])]\n"
    "    out = {'n': len(df), 'min': min(closes), 'max': max(closes),\n"
    "           'non_positive': sum(1 for c in closes if c <= 0),\n"
    "           'picks': {r['date']: float(r['close']) for _, r in pick.iterrows()}}\n"
    "except Exception as e:\n"
    "    out = {'err': str(e)[:180]}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)

_INDEX_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {'candidates_found': [n for n in dir(ak) if 'index' in n and (\n"
    "    'total' in n or 'csindex' in n or '_hi' in n)]}\n"
    "tries = [\n"
    "    ('sh000300_daily', lambda: ak.stock_zh_index_daily(symbol='sh000300')),\n"
    "    ('H00300_csindex', lambda: ak.stock_zh_index_hist_csindex(\n"
    "        symbol='H00300', start_date='20100101', end_date='20261211')),\n"
    "    ('000300_em', lambda: ak.index_zh_a_hist(\n"
    "        symbol='000300', period='daily', start_date='20100101', end_date='20261211')),\n"
    "]\n"
    "for name, fn in tries:\n"
    "    try:\n"
    "        df = fn()\n"
    "        keep = {k: v for k, v in df.iloc[0].to_dict().items()\n"
    "                      if k in ('日期', '收盘', '指数代码', '指数中文全称')}\n"
    "        out[name] = {'n': len(df), 'first': keep,\n"
    "                     'last': df.iloc[-1].to_dict()}\n"
    "    except Exception as e:\n"
    "        out[name] = {'err': str(e)[:180]}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)


_TRI_GAP_CODE = (
    "import json\n"
    "import datetime as dt\n"
    "import akshare as ak\n"
    "out = {}\n"
    "px = ak.stock_zh_index_daily(symbol='sh000300')\n"
    "px['d'] = px['date'].astype(str).str[:10]\n"
    "tr = ak.stock_zh_index_hist_csindex(symbol='H00300', start_date='20100101',\n"
    "                                    end_date='20261211')\n"
    "tr['d'] = tr['日期'].astype(str).str[:10]\n"
    "common = [d for d in tr['d'] if d in set(px['d'])]\n"
    "d0, d1 = common[0], common[-1]\n"
    "p0 = float(px[px['d'] == d0]['close'].iloc[0])\n"
    "p1 = float(px[px['d'] == d1]['close'].iloc[0])\n"
    "t0 = float(tr[tr['d'] == d0]['收盘'].iloc[0]); t1 = float(tr[tr['d'] == d1]['收盘'].iloc[0])\n"
    "yrs = (dt.date.fromisoformat(d1) - dt.date.fromisoformat(d0)).days / 365.25\n"
    "pc = (p1 / p0) ** (1 / yrs) - 1.0\n"
    "tc = (t1 / t0) ** (1 / yrs) - 1.0\n"
    "out = {'start': d0, 'end': d1, 'years': round(yrs, 2),\n"
    "       'price_start': p0, 'price_end': p1, 'tri_start': t0, 'tri_end': t1,\n"
    "       'price_cagr': round(pc, 5), 'tri_cagr': round(tc, 5),\n"
    "       'gap_pp_per_year': round((tc - pc) * 100, 2)}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)

_FACTOR_FULL_CODE = (
    "import json\n"
    "import akshare as ak\n"
    "out = {}\n"
    "for sym in ('sh601288', 'sh600519'):\n"
    "    df = ak.stock_zh_a_daily(symbol=sym, start_date='20050101', end_date='20261211',\n"
    "                             adjust='hfq-factor')\n"
    "    df = df[df['date'].astype(str).str[:4] != '1900']\n"
    "    vals = sorted((str(r['date'])[:10], float(r['hfq_factor'])) for _, r in df.iterrows())\n"
    "    mono = all(vals[i][1] <= vals[i + 1][1] + 1e-9 for i in range(len(vals) - 1))\n"
    "    out[sym] = {'n': len(vals), 'monotonic': mono, 'series': vals}\n"
    "print('__R__:' + json.dumps(out, ensure_ascii=False, default=str))\n"
)


def _conn(url: str):
    import pymysql

    return pymysql.connect(
        host=_parse_host(url),
        user=_parse_user(url),
        password=_parse_password(url),
        database=_parse_db(url),
        port=_parse_port(url),
        connect_timeout=10,
        read_timeout=180,
    )


def _query(url: str, sql: str, params: tuple) -> list[tuple]:
    conn = _conn(url)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def _run_child(code: str, timeout: int = 240) -> dict:
    """走 run_akshare 子进程，返回解析后的 JSON（失败返回 {err: ...}）。"""
    raw = run_akshare(code, None, timeout)
    if raw is None:
        return {"err": "子进程无输出（AKSHARE_MCP_DIR 未配置或 uv 不可用）"}
    line = next((x for x in raw.splitlines() if x.startswith(MARK)), None)
    if line is None:
        return {"err": f"无结果标记，原始输出尾段={raw[-200:]!r}"}
    try:
        return json.loads(line.removeprefix(MARK))
    except json.JSONDecodeError as e:
        return {"err": f"JSON 解析失败: {e}"}


def _header(text: str) -> None:
    print(f"\n### {text}")


def _dump(title: str, payload: dict) -> None:
    print(f"  {title}: {json.dumps(payload, ensure_ascii=False, default=str)[:1600]}")


def probe_adjust_values(url: str) -> list[str]:
    """P1：样本票上枚举 adjust 取值（小 IN 列表，避开已确认的大 IN 死区）。"""
    _header("P1 外部库 adjust 取值（样本票）")
    ph = ",".join(["%s"] * len(SAMPLE))
    rows = _query(
        url,
        f"SELECT adjust, count(*), min(date), max(date) FROM {PRICE_TABLE} "
        f"WHERE symbol IN ({ph}) AND date BETWEEN %s AND %s GROUP BY adjust",
        (*SAMPLE, START, END),
    )
    for adjust, n, d0, d1 in rows:
        print(f"  adjust={adjust!r:10} 行数={n:>8}  区间={d0} ~ {d1}")
    return [str(r[0]) for r in rows]


def probe_check_date_prices(url: str, adjust: str) -> None:
    """P2：检查日收盘价（减法复权在这里会直接露出负值）。"""
    _header(f"P2 检查日收盘价 外部库 adjust={adjust!r}")
    ph = ",".join(["%s"] * len(SAMPLE))
    wanted = {d.toordinal() for d in CHECK_DATES}
    day: dict[tuple[str, dt.date], float] = {}
    rows = _query(
        url,
        f"SELECT symbol, date, close FROM {PRICE_TABLE} "
        f"WHERE symbol IN ({ph}) AND adjust=%s AND date BETWEEN %s AND %s",
        (*SAMPLE, adjust, START, END),
    )
    for sym, d, close in rows:
        if d.toordinal() in wanted:
            day[(sym, d)] = close
    for sym in SAMPLE:
        cells = "  ".join(f"{d}={day.get((sym, d))}" for d in CHECK_DATES)
        print(f"     {sym}  {cells}")


def probe_yearly_average(url: str, adjust: str, ticker: str) -> None:
    """P2b：单票逐年均价（复权基线随年代漂移的幅度）。"""
    _header(f"P2b 逐年均价 外部库 adjust={adjust!r} {ticker}")
    rows = _query(
        url,
        f"SELECT date, close FROM {PRICE_TABLE} "
        "WHERE symbol=%s AND adjust=%s AND date BETWEEN %s AND %s ORDER BY date",
        (ticker, adjust, START, END),
    )
    by_year: dict[int, list[float]] = defaultdict(list)
    for d, close in rows:
        if close is not None:
            by_year[d.year].append(float(close))
    for year in sorted(by_year):
        vals = by_year[year]
        print(
            f"  {year}: avg={sum(vals) / len(vals):9.3f} "
            f"min={min(vals):9.3f} max={max(vals):9.3f} n={len(vals)}"
        )


def probe_shares_history(url: str) -> None:
    """P3：股本表历史覆盖范围（Q2 需要按日取历史总股本）。"""
    _header("P3 外部库股本表历史覆盖")
    d0, d1, n = _query(
        url,
        f"SELECT min(TRADE_DATE), max(TRADE_DATE), count(distinct TRADE_DATE) FROM {VALUE_TABLE}",
        (),
    )[0]
    print(f"  TRADE_DATE 区间={d0} ~ {d1}  不同交易日数={n}")
    for probe_date in ("2011-05-03", "2020-01-02"):
        cnt = _query(
            url,
            f"SELECT count(distinct symbol) FROM {VALUE_TABLE} WHERE TRADE_DATE=%s",
            (probe_date,),
        )
        print(f"  {probe_date} 有股本记录的股票数={cnt[0][0]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-ak", action="store_true", help="跳过 akshare 探测")
    ap.add_argument("--skip-mysql", action="store_true", help="跳过外部 MySQL 探测")
    args = ap.parse_args()

    url = settings.BACKTEST_MYSQL_URL
    print(f"BACKTEST_MYSQL_URL 已配置: {bool(url)}")
    print(f"AKSHARE_MCP_DIR 已配置: {bool(settings.AKSHARE_MCP_DIR)}")

    if url and not args.skip_mysql:
        adjusts = probe_adjust_values(url)
        primary = "qfq" if "qfq" in adjusts else (adjusts[0] if adjusts else None)
        if primary:
            probe_check_date_prices(url, primary)
            probe_yearly_average(url, primary, "601288")
        probe_shares_history(url)

    if args.skip_ak:
        return

    _header("P4 akshare 东财三口径（601288）")
    _dump("东财", _run_child(_EM_CODE))
    _header("P5 新浪日线列与流通股本（历史股本替代源）")
    _dump("新浪", _run_child(_SINA_CODE))
    _dump("新浪股本对照", _run_child(_SHARE_CHECK_CODE))
    _header("P5b 新浪复权因子序列")
    _dump("因子", _run_child(_FACTOR_CODE))
    _header("P6 腾讯 qfq（run_outcomes 口径）")
    _dump("腾讯", _run_child(_TX_CODE))
    _header("P7 基准总收益候选源")
    _dump("指数", _run_child(_INDEX_CODE, timeout=300))
    _header("P8 价格指数 vs 全收益指数年化差")
    _dump("缺口", _run_child(_TRI_GAP_CODE, timeout=300))
    _header("P9 新浪 hfq_factor 全序列与单调性")
    _dump("因子序列", _run_child(_FACTOR_FULL_CODE, timeout=300))


if __name__ == "__main__":
    main()
