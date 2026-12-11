"""财务数据入库管道 — 用本地 akshare 子进程给 screener 初筛供数。

四层（均为全市场一次调用）：
- 业绩报表（stock_yjbb_em）→ roe / gross_margin / revenue / net_income / net_margin / eps / 成长率
- 资产负债表（stock_zcfz_em）→ total_assets / total_liabilities / debt_to_equity
- 现金流量表（stock_xjll_em）→ operating_cash_flow
- F10 主要指标（RPT_F10_FINANCE_MAINFINADATA）→ current_ratio / quick_ratio / 周转率

单只接口（stock_balance_sheet_by_report_em / stock_cash_flow_sheet_by_report_em）
保留作兜底，但主路径不再逐只拉取（400+ 子进程调用会拖垮一轮 run）。
"""

from __future__ import annotations

import json
import math
import os
import subprocess
from datetime import date as _date
from datetime import timedelta

from market.akshare_executor import to_float
from market.domain import FinancialMetricEntry

_MCP_DIR_ENV = "AKSHARE_MCP_DIR"


def _run_child(code: str, timeout: int = 180) -> dict | list | None:
    """本地 akshare venv 子进程执行代码，返回 __R__ JSON payload。"""
    from core.config import settings

    mcp_dir = os.getenv(_MCP_DIR_ENV) or settings.AKSHARE_MCP_DIR
    if not mcp_dir:
        raise RuntimeError(f"{_MCP_DIR_ENV} 未配置")
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        ["uv", "run", "--directory", mcp_dir, "python", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"akshare 子进程失败: {result.stderr[-300:]}")
    stdout = result.stdout
    if "__R__:" not in stdout:
        return None
    return json.loads(stdout.split("__R__:", 1)[1])


def _num(v) -> float | None:
    f = to_float(v)
    return None if f is None or math.isnan(f) else f


def _notice_date(row: dict) -> _date | None:
    """业绩报表/财报原始行 → 公告日（Point-in-Time）。"""
    raw = row.get("最新公告日期") or row.get("NOTICE_DATE") or row.get("公告日期")
    if not raw:
        return None
    try:
        return _date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError):
        return None


def _fiscal(report_date: str) -> tuple[int, str]:
    """'2024-06-30 00:00:00' → (2024, 'Q2')。"""
    year = int(str(report_date)[:4])
    month = int(str(report_date)[5:7])
    period = {3: "Q1", 6: "Q2", 9: "Q3", 12: "Q4"}.get(month, "Q4")
    return year, period


# 业绩报表列 → 指标键（net_margin 由 net_income/revenue 推算，不在此表）
YJBB_ROW_MAP: dict[str, str] = {
    "roe": "净资产收益率",
    "gross_margin": "销售毛利率",
    "revenue": "营业总收入-营业总收入",
    "net_income": "净利润-净利润",
    "eps": "每股收益",
    "revenue_growth": "营业总收入-同比增长",
    "net_income_growth": "净利润-同比增长",
}


def parse_zcfz_row(row: dict, fiscal_year: int, fiscal_period: str) -> list[FinancialMetricEntry]:
    """全市场资产负债表行（stock_zcfz_em 列）→ 资产负债/流动性/红旗明细指标。

    debt_to_equity = 总负债 / 股东权益合计 × 100（比直接用"资产负债率"更少一层数据源换算）。
    current_ratio：datacenter CURRENT_RATIO = 流动比率 × 100，除回 100 还原倍数。
    红旗明细（2026-12 增）：monetary_funds / accounts_receivable / inventory，
    供应收/存货增速背离红旗检查用。
    """
    entries: list[FinancialMetricEntry] = []
    notice = _notice_date(row)

    def _add(metric: str, value: float | None) -> None:
        if value is not None:
            entries.append(
                FinancialMetricEntry(
                    fiscal_year=fiscal_year,
                    fiscal_period=fiscal_period,
                    metric_name=metric,
                    metric_value=value,
                    announcement_date=notice,
                )
            )

    _add("total_assets", _num(row.get("资产-总资产")))
    _add("total_liabilities", _num(row.get("负债-总负债")))
    total_liab = _num(row.get("负债-总负债"))
    total_equity = _num(row.get("股东权益合计"))
    if total_liab is not None and total_equity:
        _add("debt_to_equity", total_liab / total_equity * 100)
    cr = _num(row.get("CURRENT_RATIO"))
    if cr is not None:
        _add("current_ratio", cr / 100)
    _add("monetary_funds", _num(row.get("资产-货币资金")))
    _add("accounts_receivable", _num(row.get("资产-应收账款")))
    _add("inventory", _num(row.get("资产-存货")))
    return entries


def parse_sy_row(row: dict, fiscal_year: int, fiscal_period: str) -> list[FinancialMetricEntry]:
    """商誉专题行（stock_sy_em 列）→ goodwill_ratio（商誉/净资产，百分比口径）。

    接口「商誉占净资产比例」是小数（0.0288 = 2.88%），×100 归一到与
    debt_to_equity 等一致的百分比口径。资不抵债股可为负（pass 语义正确，
    资不抵债由偿债指标拦截）。
    注意：stock_sy_em 只列**有商誉**的公司；无商誉公司不入本表，
    由 ingest_marketwide_sy 用同报告期 zcfz 差集显式补 0（缺数据 ≠ 无商誉，
    否则红旗检查的 not_found 会误杀干净票）。
    """
    v = _num(row.get("商誉占净资产比例"))
    if v is None:
        return []
    return [
        FinancialMetricEntry(
            fiscal_year=fiscal_year,
            fiscal_period=fiscal_period,
            metric_name="goodwill_ratio",
            metric_value=v * 100,
            announcement_date=_notice_date(row),
        )
    ]


def parse_xjll_row(row: dict, fiscal_year: int, fiscal_period: str) -> list[FinancialMetricEntry]:
    """全市场现金流量表行（stock_xjll_em 列）→ operating_cash_flow。"""
    v = _num(row.get("经营性现金流-现金流量净额"))
    notice = _notice_date(row)
    if v is None:
        return []
    return [
        FinancialMetricEntry(
            fiscal_year=fiscal_year,
            fiscal_period=fiscal_period,
            metric_name="operating_cash_flow",
            metric_value=v,
            announcement_date=notice,
        )
    ]


def parse_fhps_row(row: dict, fiscal_year: int, fiscal_period: str) -> list[FinancialMetricEntry]:
    """分红送转行（stock_fhps_em 列，年度报告期）→ dividend_yield / payout_ratio。

    接口口径：股息率是小数（0.02312 = 2.312%）×100 归一；
    现金分红比例是「每10股派现 X 元」→ /10 得每股分红；
    payout_ratio = 每股分红 / 每股收益 × 100。
    无现金分红行（纯送转/无方案）不产条目——「没分红」对红旗/回报检查是
    真实信息，但不入库（该期无分红方案 ≠ 指标为 0，避免覆盖历史年度值）。
    """
    entries: list[FinancialMetricEntry] = []
    notice = row.get("最新公告日期")
    if isinstance(notice, str) and notice[:4].isdigit():
        try:
            from datetime import date as _date

            notice = _date.fromisoformat(notice[:10])
        except ValueError:
            notice = None
    notice_val = notice if not isinstance(notice, str) else None

    def _add(metric: str, value: float | None) -> None:
        if value is not None:
            entries.append(
                FinancialMetricEntry(
                    fiscal_year=fiscal_year,
                    fiscal_period=fiscal_period,
                    metric_name=metric,
                    metric_value=value,
                    announcement_date=notice_val,
                )
            )

    yield_raw = _num(row.get("现金分红-股息率"))
    _add("dividend_yield", yield_raw * 100 if yield_raw is not None else None)
    per10 = _num(row.get("现金分红-现金分红比例"))
    eps = _num(row.get("每股收益"))
    if per10 is not None and eps:
        _add("payout_ratio", (per10 / 10) / eps * 100)
    return entries


def parse_yjbb_rows(
    rows: list[dict], fiscal_year: int, fiscal_period: str
) -> list[FinancialMetricEntry]:
    """业绩报表行列表 → 指标 entries（缺值跳过；net_margin 可推算时附带）。"""
    entries: list[FinancialMetricEntry] = []
    for row in rows:
        _parse_one_yjbb(row, fiscal_year, fiscal_period, entries)
    return entries


def _parse_one_yjbb(
    row: dict, fiscal_year: int, fiscal_period: str, entries: list[FinancialMetricEntry]
) -> None:
    values: dict[str, float | None] = {}
    notice = _notice_date(row)
    for metric, col in YJBB_ROW_MAP.items():
        v = _num(row.get(col))
        values[metric] = v
        if v is not None:
            entries.append(
                FinancialMetricEntry(
                    fiscal_year=fiscal_year,
                    fiscal_period=fiscal_period,
                    metric_name=metric,
                    metric_value=v,
                    announcement_date=notice,
                )
            )
    # 净利率 = 净利润 / 营业总收入 × 100（单位对齐其他百分比指标）
    if values.get("net_income") is not None and values.get("revenue"):
        entries.append(
            FinancialMetricEntry(
                fiscal_year=fiscal_year,
                fiscal_period=fiscal_period,
                metric_name="net_margin",
                metric_value=values["net_income"] / values["revenue"] * 100,
                announcement_date=notice,
            )
        )
    return entries


# 东财 F10 主要指标（RPT_F10_FINANCE_MAINFINADATA）字段 → 指标键。
# 注意：该接口的流动比率字段是 LD（不是 CURRENT_RATIO），速动比率是 SD；
# stock_zcfz_em 原始表并没有 CURRENT_RATIO 列，故 current_ratio 只能从这里补。
MAIN_FINANCE_ROW_MAP: dict[str, str] = {
    "eps": "EPSJB",
    "current_ratio": "LD",
    "quick_ratio": "SD",
    "asset_turnover": "TOAZZL",
    "inventory_turnover": "CHZZL",
    "receivables_turnover": "YSZKZZL",
    "revenue_growth": "TOTALOPERATEREVETZ",
    "net_income_growth": "PARENTNETPROFITTZ",
    # 因子深度（F10 主要指标额外字段）
    "roic": "ROIC",
    "interest_coverage": "INTEREST_COVERAGE_RATIO",
    "cash_ratio": "CASH_RATIO",
    "fcff": "FCFF_BACK",
    "cfo_to_operating_profit": "NCO_OP",
    "tax_rate": "TAXRATE",
    "interest_debt_ratio": "INTEREST_DEBT_RATIO",
    # 银行/保险专属
    "net_interest_margin": "NET_INTEREST_MARGIN",
    "non_performing_loan": "NON_PERFORMING_LOAN",
    "gross_loans": "GROSSLOANS",
    "loan_provision_ratio": "LOAN_PROVISION_RATIO",
    "first_adequacy_ratio": "FIRST_ADEQUACY_RATIO",
    "net_roi": "NET_ROI",
    "earned_premium": "EARNED_PREMIUM",
    "solvency_ar": "SOLVENCY_AR",
}


def parse_main_finance_row(
    row: dict, fiscal_year: int, fiscal_period: str
) -> list[FinancialMetricEntry]:
    """F10 主要指标行 → eps / 流动比率 / 速动比率 / 周转率 / 成长率。"""
    entries: list[FinancialMetricEntry] = []
    notice = _notice_date(row)
    for metric, column in MAIN_FINANCE_ROW_MAP.items():
        value = _num(row.get(column))
        if value is not None:
            entries.append(
                FinancialMetricEntry(
                    fiscal_year=fiscal_year,
                    fiscal_period=fiscal_period,
                    metric_name=metric,
                    metric_value=value,
                    announcement_date=notice,
                )
            )
    return entries


# ── 拉取层（子进程） ─────────────────────────────────────────────


# akshare 子进程公共头 — 2026-10-22 东财风控三连：
# ① 无浏览器 UA 的请求直接断连 → 打默认 UA
# ② clash 代理对东财域名断连 → NO_PROXY 直连
# ③ 连续分页请求会被掐连接 → urllib3 Retry 自动重试兜底
_AKSHARE_PROLOGUE = (
    "import os\n"
    "os.environ['NO_PROXY'] = '*'\n"
    "for _k in ('HTTP_PROXY','HTTPS_PROXY','http_proxy','https_proxy','ALL_PROXY','all_proxy'):\n"
    "    os.environ.pop(_k, None)\n"
    "import socket\n"
    "_orig_gai = socket.getaddrinfo\n"
    "socket.getaddrinfo = lambda *a, **k: [r for r in _orig_gai(*a, **k) if r[0] == socket.AF_INET]\n"
    "import requests\n"
    "from requests.adapters import HTTPAdapter\n"
    "from urllib3.util.retry import Retry\n"
    "_orig_send = HTTPAdapter.send\n"
    "def _send_with_ua(self, request, *a, **k):\n"
    "    request.headers.setdefault('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36')\n"
    "    return _orig_send(self, request, *a, **k)\n"
    "HTTPAdapter.send = _send_with_ua\n"
    "_retry = Retry(total=4, backoff_factor=1.5, status_forcelist=[502, 503, 504], allowed_methods=None)\n"
    "_orig_init = HTTPAdapter.__init__\n"
    "def _init_with_retry(self, *a, **k):\n"
    "    k.setdefault('max_retries', _retry)\n"
    "    return _orig_init(self, *a, **k)\n"
    "HTTPAdapter.__init__ = _init_with_retry\n"
)

# 全市场 F10 主要指标（东财 datacenter）。分页 500/页，通常 ~27 页（含新三板）。
_MAIN_FINANCE_CODE = (
    _AKSHARE_PROLOGUE
    + "import json, time\n"
    + "import requests\n"
    + "_URL = 'https://datacenter.eastmoney.com/securities/api/data/get'\n"
    + "_rows = []\n"
    + "_page = 1\n"
    + "while True:\n"
    + "    _params = {\n"
    + "        'type': 'RPT_F10_FINANCE_MAINFINADATA',\n"
    + "        'sty': 'APP_F10_MAINFINADATA',\n"
    + "        'quoteColumns': '',\n"
    + "        'filter': \"(REPORT_DATE='__DATE__')\",\n"
    + "        'p': str(_page),\n"
    + "        'ps': '500',\n"
    + "        'sr': '-1',\n"
    + "        'st': 'REPORT_DATE',\n"
    + "        'source': 'HSF10',\n"
    + "        'client': 'PC',\n"
    + "    }\n"
    + "    _r = requests.get(_URL, params=_params, timeout=60)\n"
    + "    _r.raise_for_status()\n"
    + "    _res = _r.json().get('result') or {}\n"
    + "    _batch = _res.get('data') or []\n"
    + "    _rows.extend(_batch)\n"
    + "    if not _batch or _page >= int(_res.get('pages') or 1):\n"
    + "        break\n"
    + "    _page += 1\n"
    + "    time.sleep(0.2)\n"
    + "print('__R__:' + json.dumps(_rows, ensure_ascii=False, default=str))\n"
)


async def fetch_yjbb_raw(date: str) -> list[dict]:
    """全市场业绩报表原始行（akshare 子进程，一次调用覆盖 ~5000 只）。

    date 形如 '20240930'（报告期）。
    """
    import asyncio

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + f"df = ak.stock_yjbb_em(date={date!r})\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), ensure_ascii=False, default=str))\n'
    )
    return await asyncio.to_thread(_run_child, code, 300)


async def fetch_zcfz_raw(date: str) -> list[dict]:
    """全市场资产负债表原始行（stock_zcfz_em，一次调用覆盖 ~5000 只）。

    含 资产-总资产 / 负债-总负债 / 股东权益合计 / 资产负债率 / CURRENT_RATIO。
    CURRENT_RATIO = 流动比率 × 100（茅台 509.00 ↔ F10 真实 5.09 交叉验证）。
    """
    import asyncio

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + f"df = ak.stock_zcfz_em(date={date!r})\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), ensure_ascii=False, default=str))\n'
    )
    return await asyncio.to_thread(_run_child, code, 300)


async def fetch_xjll_raw(date: str) -> list[dict]:
    """全市场现金流量表原始行（stock_xjll_em，一次调用覆盖 ~5000 只）。"""
    import asyncio

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + f"df = ak.stock_xjll_em(date={date!r})\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), ensure_ascii=False, default=str))\n'
    )
    return await asyncio.to_thread(_run_child, code, 300)


async def fetch_sy_raw(date: str) -> list[dict]:
    """全市场商誉专题原始行（stock_sy_em——只含**有商誉**的公司）。"""
    import asyncio

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + f"df = ak.stock_sy_em(date={date!r})\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), ensure_ascii=False, default=str))\n'
    )
    return await asyncio.to_thread(_run_child, code, 300)


async def fetch_fhps_raw(date: str) -> list[dict]:
    """全市场分红送转原始行（stock_fhps_em，**年度**报告期 date 形如 '20251231'）。"""
    import asyncio

    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + f"df = ak.stock_fhps_em(date={date!r})\n"
        + 'print("__R__:" + json.dumps(df.to_dict(orient="records"), ensure_ascii=False, default=str))\n'
    )
    return await asyncio.to_thread(_run_child, code, 300)


async def fetch_main_finance_raw(date: str) -> list[dict]:
    """全市场 F10 主要指标原始行（date 形如 '20260630'）。"""
    import asyncio

    date_fmt = f"{date[:4]}-{date[4:6]}-{date[6:8]}"
    code = _MAIN_FINANCE_CODE.replace("__DATE__", date_fmt)
    return await asyncio.to_thread(_run_child, code, 420)


_GPZY_CODE = (
    _AKSHARE_PROLOGUE
    + "import akshare as ak, json\n"
    + "df = ak.stock_gpzy_pledge_ratio_em()\n"
    + 'print("__R__:" + json.dumps(df.to_dict(orient="records"),'
    + ' ensure_ascii=False, default=str))\n'
)


async def fetch_pledge_raw() -> list[dict]:
    """全市场股权质押快照（stock_gpzy_pledge_ratio_em，只含有质押的公司）。"""
    import asyncio

    return await asyncio.to_thread(_run_child, _GPZY_CODE, 120)


_BOND_RATE_CODE = (
    _AKSHARE_PROLOGUE
    + "import akshare as ak, json\n"
    + "df = ak.bond_zh_us_rate()\n"
    + "row = df.tail(1).iloc[0]\n"
    + 'print("__R__:" + json.dumps({"date": str(row.iloc[0]),'
    + ' "cn_10y": float(row["中国国债收益率10年"])}))\n'
)

_BOND_RATE_HISTORY_CODE = (
    _AKSHARE_PROLOGUE
    + "import akshare as ak, json\n"
    + "df = ak.bond_zh_us_rate()\n"
    + 'out = [{"date": str(row.iloc[0]), "cn_10y": float(row["中国国债收益率10年"])} '
    + "for _, row in df.iterrows() if row[\"中国国债收益率10年\"] is not None]\n"
    + 'print("__R__:" + json.dumps(out, ensure_ascii=False, default=str))\n'
)


async def fetch_bond_rate() -> dict | None:
    """最新中国 10 年期国债收益率（bond_zh_us_rate，单值快照）。

    返回 {"date": "YYYY-MM-DD", "cn_10y": 百分数}；失败返回 None
    （国债数据缺失只影响 earnings_yield_spread 指标，不阻塞初筛）。
    """
    import asyncio

    from core.logging import logger

    try:
        result = await asyncio.to_thread(_run_child, _BOND_RATE_CODE, 120)
    except Exception as e:  # noqa: BLE001 — 单值快照失败降级为缺失
        logger.warning("国债收益率拉取失败: %s", e)
        return None
    return result if isinstance(result, dict) else None


async def fetch_bond_rate_history() -> list[dict]:
    """中国 10 年期国债收益率历史序列，供回测按调仓日做 point-in-time 取值。"""
    import asyncio

    from core.logging import logger

    try:
        rows = await asyncio.to_thread(_run_child, _BOND_RATE_HISTORY_CODE, 120)
    except Exception as e:  # noqa: BLE001 — 历史利率失败仅降级估值锚
        logger.warning("国债收益率历史拉取失败: %s", e)
        return []
    out = []
    for row in rows or []:
        try:
            date = _date.fromisoformat(str(row.get("date"))[:10])
            value = float(row.get("cn_10y"))
        except (TypeError, ValueError):
            continue
        if value > 0:
            out.append({"date": date, "cn_10y": value})
    out.sort(key=lambda item: item["date"])
    return out


def _child_single(ticker: str, fn: str) -> dict:
    """单只报表拉取子进程模板（fn: akshare 函数名）。"""
    sec = f"{'SH' if ticker.startswith(('6', '9')) else 'SZ'}{ticker}"
    code = (
        _AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + f"df = ak.{fn}(symbol={sec!r})\n"
        + 'print("__R__:" + json.dumps(df.iloc[0].to_dict(), ensure_ascii=False, default=str))\n'
    )
    out = _run_child(code, 120)
    return out if isinstance(out, dict) else {}


# ── 编排层 ───────────────────────────────────────────────────────


async def ingest_marketwide_yjbb(db, date: str) -> int:
    """全市场业绩报表灌库（roe/gross_margin/revenue/net_income/net_margin）。

    返回成功入库的公司数。单行解析失败跳过该行。
    """
    from core.logging import logger

    raw = await fetch_yjbb_raw(date)
    year, period = _fiscal(f"{date[:4]}-{date[4:6]}-{date[6:8]} 00:00:00")
    collected: dict[str, list] = {}
    for row in raw:
        ticker = str(row.get("股票代码") or "").strip()
        if len(ticker) != 6 or not ticker.isdigit():
            continue
        try:
            entries = parse_yjbb_rows([row], fiscal_year=year, fiscal_period=period)
            if entries:
                collected.setdefault(ticker, []).extend(entries)
        except Exception as e:  # noqa: BLE001 — 单行失败不阻塞全市场
            logger.warning("yjbb 行入库失败 %s: %s", ticker, e)
    ok = await upsert_metrics_batch(db, collected)
    logger.info("全市场业绩报表入库: %d/%d 家（%d 行）", len(collected), len(raw), ok)
    return len(collected)


def _latest_report_date(today: _date | None = None) -> str:
    """今天 → 最近一个已披露的季度末 'YYYYMMDD'（季报披露滞后约 1 个月）。"""
    today = today or _date.today()
    quarter_ends = [(3, 31), (6, 30), (9, 30), (12, 31)]
    # 披露滞后：季末后 45 天内用上一期
    anchor = today - timedelta(days=45)
    candidates = [_date(anchor.year, m, d) for m, d in quarter_ends]
    past = [d for d in candidates if d <= anchor]
    if not past:
        past = [_date(anchor.year - 1, 12, 31)]
    latest = max(past)
    return f"{latest.year}{latest.month:02d}{latest.day:02d}"


async def ingest_marketwide_zcfz(db, date: str) -> int:
    """全市场资产负债表灌库（total_assets/total_liabilities/debt_to_equity/current_ratio）。"""
    from core.logging import logger

    raw = await fetch_zcfz_raw(date)
    collected: dict[str, list] = {}
    for row in raw:
        ticker = str(row.get("股票代码") or "").strip()
        if len(ticker) != 6 or not ticker.isdigit():
            continue
        try:
            entries = parse_zcfz_row(
                row,
                fiscal_year=int(date[:4]),
                fiscal_period=_fiscal(f"{date[:4]}-{date[4:6]}-{date[6:8]} 00:00:00")[1],
            )
            if entries:
                collected.setdefault(ticker, []).extend(entries)
        except Exception as e:  # noqa: BLE001 — 单行失败不阻塞全市场
            logger.warning("zcfz 行入库失败 %s: %s", ticker, e)
    ok = await upsert_metrics_batch(db, collected)
    logger.info("全市场资产负债表入库: %d/%d 家（%d 行）", len(collected), len(raw), ok)
    return len(collected)


async def ingest_marketwide_xjll(db, date: str) -> int:
    """全市场现金流量表灌库（operating_cash_flow）。"""
    from core.logging import logger

    raw = await fetch_xjll_raw(date)
    collected: dict[str, list] = {}
    for row in raw:
        ticker = str(row.get("股票代码") or "").strip()
        if len(ticker) != 6 or not ticker.isdigit():
            continue
        try:
            entries = parse_xjll_row(
                row,
                fiscal_year=int(date[:4]),
                fiscal_period=_fiscal(f"{date[:4]}-{date[4:6]}-{date[6:8]} 00:00:00")[1],
            )
            if entries:
                collected.setdefault(ticker, []).extend(entries)
        except Exception as e:  # noqa: BLE001 — 单行失败不阻塞全市场
            logger.warning("xjll 行入库失败 %s: %s", ticker, e)
    ok = await upsert_metrics_batch(db, collected)
    logger.info("全市场现金流量表入库: %d/%d 家（%d 行）", len(collected), len(raw), ok)
    return len(collected)


async def ingest_marketwide_sy(db, date: str) -> int:
    """全市场商誉灌库（goodwill_ratio）。

    stock_sy_em 只列有商誉的公司；对全市场（company 表活跃 A 股）做差集，
    无商誉公司显式补 0——红旗检查里「缺指标」会被判 not_found/insufficient，
    必须区分「无商誉（0，干净）」和「未入库（缺，存疑）」。
    """
    from sqlalchemy import select

    from core.logging import logger
    from market.models import FinancialMetric

    raw = await fetch_sy_raw(date)
    year, period = _fiscal(f"{date[:4]}-{date[4:6]}-{date[6:8]} 00:00:00")
    collected: dict[str, list] = {}
    has_sy: set[str] = set()
    for row in raw:
        ticker = str(row.get("股票代码") or "").strip()
        if len(ticker) != 6 or not ticker.isdigit():
            continue
        try:
            entries = parse_sy_row(row, fiscal_year=year, fiscal_period=period)
            if entries:
                collected.setdefault(ticker, []).extend(entries)
                has_sy.add(ticker)
        except Exception as e:  # noqa: BLE001 — 单行失败不阻塞全市场
            logger.warning("sy 行入库失败 %s: %s", ticker, e)

    # 全市场清单用同报告期 zcfz 的 ticker 集合（同为全市场接口、天然按期对齐；
    # company/stock_industry 表为空，stock_prices 只剩 233 只不可用）
    universe = set(
        (
            await db.execute(
                select(FinancialMetric.ticker)
                .where(
                    FinancialMetric.metric_name == "total_assets",
                    FinancialMetric.fiscal_year == year,
                    FinancialMetric.fiscal_period == period,
                )
                .distinct()
            )
        ).scalars().all()
    )
    zero_count = 0
    for ticker in universe - has_sy:
        collected.setdefault(ticker, []).append(
            FinancialMetricEntry(
                fiscal_year=year,
                fiscal_period=period,
                metric_name="goodwill_ratio",
                metric_value=0.0,
            )
        )
        zero_count += 1
    ok = await upsert_metrics_batch(db, collected)
    logger.info(
        "全市场商誉入库: %d 家有商誉 + %d 家补零（共 %d 行）", len(has_sy), zero_count, ok
    )
    return len(collected)


async def ingest_marketwide_fhps(db, date: str) -> int:
    """全市场分红送转灌库（dividend_yield / payout_ratio，年度报告期）。

    date 形如 '20251231'——fhps_em 只接受年度报告期，季报无分红方案。
    只产实际有现金分红的行；股票代码列名为「代码」（区别于 zcfz/sy）。
    """
    from core.logging import logger

    raw = await fetch_fhps_raw(date)
    year = int(date[:4])
    collected: dict[str, list] = {}
    for row in raw:
        ticker = str(row.get("代码") or "").strip()
        if len(ticker) != 6 or not ticker.isdigit():
            continue
        try:
            entries = parse_fhps_row(row, fiscal_year=year, fiscal_period="Q4")
            if entries:
                collected.setdefault(ticker, []).extend(entries)
        except Exception as e:  # noqa: BLE001 — 单行失败不阻塞全市场
            logger.warning("fhps 行入库失败 %s: %s", ticker, e)
    ok = await upsert_metrics_batch(db, collected)
    logger.info("全市场分红送转入库: %d/%d 家（%d 行）", len(collected), len(raw), ok)
    return len(collected)


async def ingest_marketwide_pledge(db) -> int:
    """全市场质押快照灌库（market.stock_pledge，先删再插幂等）。

    v4-T6a：fact_checks.pledge_ratio 数据源。只含有质押的公司——
    不在表 = 无质押（检查器按 pass 处理，不入 0 行）。
    """
    from datetime import UTC, datetime

    from sqlalchemy import delete

    from core.logging import logger
    from market.models import StockPledge

    raw = await fetch_pledge_raw()
    rows: list[dict] = []
    for row in raw:
        ticker = str(row.get("股票代码") or "").strip()
        ratio = _num(row.get("质押比例"))
        if len(ticker) != 6 or not ticker.isdigit() or ratio is None or ratio <= 0:
            continue
        trade_date = row.get("交易日期")
        # 接口给 epoch 毫秒或 'YYYY-MM-DD' 字符串
        if isinstance(trade_date, (int, float)):
            trade_date = datetime.fromtimestamp(trade_date / 1000, tz=UTC).date()
        else:
            try:
                trade_date = _date.fromisoformat(str(trade_date)[:10])
            except (TypeError, ValueError):
                trade_date = _date.today()
        rows.append({"ticker": ticker, "pledge_ratio": ratio, "trade_date": trade_date})

    await db.execute(delete(StockPledge))
    if rows:
        db.add_all(StockPledge(**r) for r in rows)
    await db.flush()
    logger.info("全市场质押快照入库: %d 家（共 %d 行原始）", len(rows), len(raw))
    return len(rows)


async def refresh_pledge_snapshot() -> dict:
    """定时 job 入口：全市场质押快照刷新（T8）。

    自开 managed_session，模式同 outcomes.backfill_outcomes。
    ingest_marketwide_pledge 幂等（先删再插），全量重灌 ~6s。
    """
    from core.database import managed_session

    async with managed_session() as db:
        count = await ingest_marketwide_pledge(db)
        await db.commit()
    return {"ingested": count}
# 当前选股池只覆盖 A 股（沪/深/北交所）；F10 全市场接口还含新三板，入库前过滤。
_A_SHARE_PREFIXES = ("00", "30", "60", "68", "92")


async def ingest_marketwide_main_finance(db, date: str | None = None) -> int:
    """全市场 F10 主要指标灌库（eps/流动/速动/周转/成长率）。

    接口返回含新三板（83/87/4x 等），只保留 A 股前缀，避免无关数据入库。
    返回成功入库的公司数。
    """
    from core.logging import logger

    date = date or _latest_report_date()
    raw = await fetch_main_finance_raw(date)
    collected: dict[str, list] = {}
    for row in raw:
        ticker = str(row.get("SECURITY_CODE") or "").strip()
        if len(ticker) != 6 or not ticker.isdigit() or not ticker.startswith(_A_SHARE_PREFIXES):
            continue
        try:
            year, period = _fiscal(
                str(row.get("REPORT_DATE") or f"{date[:4]}-{date[4:6]}-{date[6:8]} 00:00:00")
            )
            entries = parse_main_finance_row(row, year, period)
            if entries:
                collected.setdefault(ticker, []).extend(entries)
        except Exception as e:  # noqa: BLE001 — 单行失败不阻塞全市场
            logger.warning("F10 主要指标行入库失败 %s: %s", ticker, e)
    ok = await upsert_metrics_batch(db, collected)
    logger.info("全市场 F10 主要指标入库: %d/%d 家（%d 行）", len(collected), len(raw), ok)
    return len(collected)


async def ingest_marketwide_bs_cf(db, date: str | None = None) -> int:
    """全市场 bs/cf 灌库（zcfz + xjll 各一次调用，替代逐只补采）。

    zcfz/xjll 相互隔离。date 缺省取最近已披露报告期。返回成功入库的公司数。
    """
    date = date or _latest_report_date()
    total = 0
    try:
        total += await ingest_marketwide_zcfz(db, date)
    except Exception as e:  # noqa: BLE001 — zcfz 挂不阻塞 xjll
        from core.logging import logger

        logger.warning("全市场资产负债表拉取失败: %s", e)
    try:
        total += await ingest_marketwide_xjll(db, date)
    except Exception as e:  # noqa: BLE001 — xjll 挂不阻塞 zcfz
        from core.logging import logger

        logger.warning("全市场现金流量表拉取失败: %s", e)
    return total


# ── 入库层 ───────────────────────────────────────────────────────

# 指标 → 单位（FinancialMetricUnit 值）
_UNIT_MAP = {
    "roe": "%",
    "gross_margin": "%",
    "net_margin": "%",
    "revenue": "元",
    "net_income": "元",
    "eps": "元",
    "operating_cash_flow": "元",
    "total_assets": "元",
    "total_liabilities": "元",
    "debt_to_equity": "%",
    "current_ratio": "倍",
    "quick_ratio": "倍",
    "asset_turnover": "次",
    "inventory_turnover": "次",
    "receivables_turnover": "次",
    "revenue_growth": "%",
    "net_income_growth": "%",
    "roic": "%",
    "interest_coverage": "倍",
    "cash_ratio": "倍",
    "fcff": "元",
    "cfo_to_operating_profit": "倍",
    "tax_rate": "%",
    "interest_debt_ratio": "%",
    "peg": "倍",
    "fcf_yield": "%",
    "net_interest_margin": "%",
    "non_performing_loan": "元",
    "gross_loans": "元",
    "loan_provision_ratio": "%",
    "first_adequacy_ratio": "%",
    "net_roi": "%",
    "earned_premium": "元",
    "solvency_ar": "%",
    "npl_ratio": "%",
}


async def upsert_metrics(db, ticker: str, entries: list) -> int:
    """entries → market.financial_metrics（同 ticker 同期同指标幂等覆盖）。

    返回实际写入行数。
    """
    from datetime import datetime

    from sqlalchemy import delete

    from market.models import FinancialMetric

    # 去重（同 metric 只保留最后一条）
    unique: dict[str, FinancialMetricEntry] = {}
    for e in entries:
        unique[e.metric_name] = e

    if not unique:
        return 0

    # 幂等：先删同 ticker 同期同指标旧行
    await db.execute(
        delete(FinancialMetric).where(
            FinancialMetric.ticker == ticker,
            FinancialMetric.fiscal_year == entries[0].fiscal_year,
            FinancialMetric.fiscal_period == entries[0].fiscal_period,
            FinancialMetric.metric_name.in_(list(unique)),
        )
    )

    now = datetime.utcnow()
    for metric, e in unique.items():
        db.add(
            FinancialMetric(
                ticker=ticker,
                fiscal_year=e.fiscal_year,
                fiscal_period=e.fiscal_period,
                metric_name=metric,
                metric_value=e.metric_value,
                metric_unit=_UNIT_MAP.get(metric),
                reported_at=now,
                announcement_date=e.announcement_date,
            )
        )
    return len(unique)


async def upsert_metrics_batch(db, data: dict[str, list]) -> int:
    """多 ticker 批量灌库：按 (ticker, year, period) 分组各一条 DELETE，
    然后一次 bulk insert（逐 ticker delete+insert 在全市场 5000 只时是上万次往返）。

    data 形如 {ticker: [FinancialMetricEntry, ...]}，entries 可含多个报告期。
    返回实际写入行数。空数据 no-op。
    """
    from collections import defaultdict
    from datetime import datetime

    from sqlalchemy import delete

    from market.models import FinancialMetric

    if not data:
        return 0

    # 去重：(ticker, year, period, metric) 只留最后一条
    unique: dict[tuple, FinancialMetricEntry] = {}
    for ticker, entries in data.items():
        ticker = str(ticker).strip()
        if not ticker:
            continue
        for e in entries:
            unique[(ticker, e.fiscal_year, e.fiscal_period, e.metric_name)] = e
    if not unique:
        return 0

    # 按 (ticker, year, period) 分组删除旧行
    groups: dict[tuple, set[str]] = defaultdict(set)
    for ticker, year, period, metric in unique:
        groups[(ticker, year, period)].add(metric)
    for (ticker, year, period), metrics in groups.items():
        await db.execute(
            delete(FinancialMetric).where(
                FinancialMetric.ticker == ticker,
                FinancialMetric.fiscal_year == year,
                FinancialMetric.fiscal_period == period,
                FinancialMetric.metric_name.in_(metrics),
            )
        )

    now = datetime.utcnow()
    db.add_all(
        FinancialMetric(
            ticker=ticker,
            fiscal_year=e.fiscal_year,
            fiscal_period=e.fiscal_period,
            metric_name=e.metric_name,
            metric_value=e.metric_value,
            metric_unit=_UNIT_MAP.get(e.metric_name),
            reported_at=now,
            announcement_date=e.announcement_date,
        )
        for (ticker, _y, _p, _m), e in unique.items()
    )
    return len(unique)
