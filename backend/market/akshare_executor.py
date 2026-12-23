"""Shared utilities for akshare subprocess execution and data parsing."""

from __future__ import annotations

import json as _json
import os as _os
import re as _re
import subprocess as _sp
from datetime import date as _date

from core.config import settings
from core.logging import logger

# Only safe symbol characters may reach the akshare subprocess.
# Defense in depth: even though tickers are now passed as environment
# variables (data, never code), reject anything unusual up front so no
# other consumer can be tricked into embedding a hostile value.
_SAFE_TICKER_RE = _re.compile(r"^[A-Za-z0-9._\-]{1,20}$")


def is_a_stock(ticker: str) -> bool:
    """Check if ticker is a Chinese A-stock (all digits, 6 chars)."""
    return ticker.strip().isdigit() and len(ticker.strip()) == 6


def build_akshare_env(ticker: str) -> dict[str, str]:
    """Build env vars for the akshare subprocess — pass ticker as data, never code.

    The child code reads ``os.environ["AKSHARE_TICKER"]`` instead of having the
    value interpolated into source, which makes code injection impossible.
    The allowlist below is defense in depth: unsupported characters raise
    ``ValueError`` so callers can fall back to the next data layer.

    The returned key is intentionally *unprefixed*: ``run_akshare`` exports
    every value as ``AKSHARE_<KEY>``, so ``{"TICKER": ...}`` reaches the child
    as ``AKSHARE_TICKER`` (the key the child code reads).
    """
    if not isinstance(ticker, str) or not _SAFE_TICKER_RE.match(ticker):
        raise ValueError(f"Unsafe ticker for akshare subprocess: {ticker!r}")
    return {"TICKER": ticker}


# akshare 子进程公共头 — 2026-10-22 东财风控三连：
# ① 无浏览器 UA 的请求直接断连 → 打默认 UA
# ② clash 代理对东财域名断连 → NO_PROXY 直连
# ③ 连续分页请求会被掐连接 → urllib3 Retry 自动重试兜底
AKSHARE_PROLOGUE = (
    "import os\n"
    "os.environ['NO_PROXY'] = '*'\n"
    "for _k in ('HTTP_PROXY','HTTPS_PROXY','http_proxy','https_proxy','ALL_PROXY','all_proxy'):\n"
    "    os.environ.pop(_k, None)\n"
    "import socket\n"
    "_orig_gai = socket.getaddrinfo\n"
    "socket.getaddrinfo = lambda *a, **k: "
    "[r for r in _orig_gai(*a, **k) if r[0] == socket.AF_INET]\n"
    "import requests\n"
    "from requests.adapters import HTTPAdapter\n"
    "from urllib3.util.retry import Retry\n"
    "_orig_send = HTTPAdapter.send\n"
    "def _send_with_ua(self, request, *a, **k):\n"
    "    request.headers.setdefault('User-Agent', "
    "'Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/120 Safari/537.36')\n"
    "    return _orig_send(self, request, *a, **k)\n"
    "HTTPAdapter.send = _send_with_ua\n"
    "_retry = Retry(total=4, backoff_factor=1.5, "
    "status_forcelist=[502, 503, 504], allowed_methods=None)\n"
    "_orig_init = HTTPAdapter.__init__\n"
    "def _init_with_retry(self, *a, **k):\n"
    "    k.setdefault('max_retries', _retry)\n"
    "    return _orig_init(self, *a, **k)\n"
    "HTTPAdapter.__init__ = _init_with_retry\n"
)


def _run_subprocess(
    code: str, env_args: dict[str, str] | None, timeout: int
) -> tuple[str | None, str | None]:
    """执行 akshare 子进程（全仓库唯一 `subprocess.run` 入口）。

    返回 ``(stdout, error)``：成功时 error 为 None；任何失败（未配置目录、
    非零退出、超时/启动异常）都记录 warning 并返回错误描述，由上层选择
    返回 None 或抛 RuntimeError。
    """
    akshare_mcp_dir = _os.getenv("AKSHARE_MCP_DIR") or settings.AKSHARE_MCP_DIR
    if not akshare_mcp_dir:
        msg = "AKSHARE_MCP_DIR not configured — subprocess layer disabled"
        logger.warning("  [akshare] %s", msg)
        return None, msg
    # 继承完整环境（Windows 下裁剪环境会破坏 Winsock 初始化），仅覆盖必要项
    env = _os.environ.copy()
    env["NO_PROXY"] = "localhost,127.0.0.0/8,::1"
    env["no_proxy"] = "localhost,127.0.0.0/8,::1"
    # 强制子进程 stdout 用 UTF-8（中文 Windows 默认 GBK 会解码失败）
    env["PYTHONIOENCODING"] = "utf-8"
    if env_args:
        env.update({f"AKSHARE_{k}": v for k, v in env_args.items()})
    try:
        result = _sp.run(
            ["uv", "run", "--directory", akshare_mcp_dir, "python", "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except Exception as e:
        logger.warning("  [akshare] 子进程执行异常: %s", e)
        return None, f"akshare 子进程执行异常: {e}"
    if result.returncode != 0:
        stderr_tail = (result.stderr or "")[-300:]
        logger.warning(
            "  [akshare] 子进程失败 rc=%s stderr_tail=%s",
            result.returncode,
            stderr_tail,
        )
        return None, f"akshare 子进程失败: {stderr_tail}"
    return result.stdout, None


def run_akshare(code: str, env_args: dict[str, str] | None = None, timeout: int = 60) -> str | None:
    """Run akshare Python code in akshare_mcp venv and return stdout (None on failure).

    ``env_args`` values are exported to the child as ``AKSHARE_<KEY>``
    environment variables — never embedded in ``code``.
    ``timeout`` 默认 60s；全市场批量采集等重任务可调大。
    """
    stdout, _error = _run_subprocess(code, env_args, timeout)
    return stdout


def run_akshare_payload(
    code: str,
    env_args: dict[str, str] | None = None,
    timeout: int = 180,
) -> dict | list | None:
    """执行子进程并解析 ``__R__:`` 后的 JSON payload。

    失败（未配置/非零退出/超时）统一抛 ``RuntimeError``；无 ``__R__:`` 标记
    返回 None（与历史 ``screener.ingest._run_child`` 行为一致）。
    """
    stdout, error = _run_subprocess(code, env_args, timeout)
    if error is not None:
        raise RuntimeError(error)
    if stdout is None or "__R__:" not in stdout:
        return None
    return _json.loads(stdout.split("__R__:", 1)[1])


def tx_symbol(ticker: str) -> str:
    """Convert 6-digit A-stock code to Tencent format (sz/sh prefix)."""
    return f"sh{ticker}" if ticker.startswith("6") else f"sz{ticker}"


def to_float(v) -> float | None:
    """Safely convert value to float."""
    if v is None:
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def parse_mcp_table(text: str) -> list[dict]:
    """Parse pandas DataFrame text table → list[dict]."""
    lines = text.strip().split("\n")
    if len(lines) < 2:
        return []
    header_line = lines[0]
    headers = [h.strip() for h in header_line.split("  ") if h.strip()]
    results = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = [p for p in line.split("  ") if p.strip()]
        if parts and parts[0].isdigit():
            parts = parts[1:]
        if len(parts) == len(headers):
            results.append(dict(zip(headers, parts)))
        elif len(parts) > 0:
            row = {}
            for i, h in enumerate(headers):
                row[h] = parts[i] if i < len(parts) else ""
            results.append(row)
    return results


async def fetch_prices_via_mcp_cloud(ticker: str) -> list[dict]:
    """Layer 3: call cloud MCP server's stock_zh_a_hist tool."""
    if not settings.AKSHARE_CLOUD_MCP_URL:
        return []
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import TextContent

    http_client = httpx.AsyncClient(verify=False, timeout=30)
    try:
        async with streamable_http_client(
            settings.AKSHARE_CLOUD_MCP_URL, http_client=http_client
        ) as (
            read,
            write,
            _get_id,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "stock_zh_a_hist",
                    {
                        "symbol": ticker,
                        "period": "daily",
                        "adjust": "",
                    },
                )
                rows = []
                for c in result.content:
                    if isinstance(c, TextContent):
                        rows.extend(parse_mcp_table(c.text))
                if not rows:
                    return []

                prices = []
                for r in rows:
                    date_str = r.get("日期", "")
                    if not date_str:
                        continue
                    prices.append(
                        {
                            "date": _date.fromisoformat(str(date_str)[:10]),
                            "open": to_float(r.get("开盘")),
                            "high": to_float(r.get("最高")),
                            "low": to_float(r.get("最低")),
                            "close": to_float(r.get("收盘")),
                            "volume": to_float(r.get("成交量", 0)) or 0,
                        }
                    )
                return prices
    finally:
        await http_client.aclose()
