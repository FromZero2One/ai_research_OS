"""Application configuration via pydantic-settings."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- App ---
    APP_NAME: str = "AI Research OS"
    APP_VERSION: str = "0.1.0"
    ENV: Literal["development", "staging", "production"] = "development"

    # --- Database ---
    DATABASE_URL: str = "postgresql+asyncpg://airesearch:airesearch_dev@127.0.0.1:5432/airesearch"
    DATABASE_ECHO: bool = False
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    # --- Redis ---
    REDIS_URL: str = "redis://127.0.0.1:6380/0"  # docker-compose exposes 6380→6379
    REDIS_TTL: int = 3600

    # --- External data sources (machine-specific, override in .env) ---
    # Directory of the akshare_mcp venv used for the subprocess data layer (空则未配置)。
    AKSHARE_MCP_DIR: str = ""
    # Optional cloud MCP endpoint (fallback layer). Empty disables the layer.
    AKSHARE_CLOUD_MCP_URL: str = ""
    # 原始采集落盘目录（相对路径按 backend/ 解析，已 gitignore）
    RAW_LANDING_DIR: str = "data/raw"
    # raw landing 保留天数（超期日期目录由日更管道 / tools/prune_raw_landing.py 清理）
    RAW_RETENTION_DAYS: int = 90
    # Backtest: 交易成本与无风险利率（费率/年化）
    BACKTEST_COMMISSION_RATE: float = 0.0003  # 单边佣金 万三
    BACKTEST_STAMP_DUTY_RATE: float = 0.0005  # 卖出印花税 0.05%
    BACKTEST_SLIPPAGE_RATE: float = 0.001  # 单边滑点 0.1%
    BACKTEST_RISK_FREE_RATE: float = 0.02  # 年化无风险利率（Sharpe/Sortino）

    # --- Scheduling ---
    # Screener 股票池卫生（ST/停牌之外的最低交易门槛）
    SCREENER_MIN_TURNOVER: float = 0.05  # 换手率下限（%）
    SCREENER_MIN_MARKET_CAP: float = 1e9  # 总市值下限（元，10亿）
    SCREENER_MAX_PER_INDUSTRY: int = 8  # 单次候选每个行业上限

    SCHEDULER_ENABLED: bool = True
    # 统一日更管道（工作日 18:00 收盘后）：行情日更 → 财务刷新 → freshness → 选股。
    # 替代原 MARKET_DATA_SCHEDULE / FINANCIAL_DATA_SCHEDULE / SCREENER_SCHEDULE
    # 三个独立 cron；子步骤仍可经 /api/v1/scheduler/run/{job_name} 手动触发。
    DAILY_PIPELINE_SCHEDULE: str = "0 18 * * 1-5"
    # 前瞻跟踪回填：推荐收益到期计算（盘前跑，避开收盘后的数据同步窗口）
    OUTCOMES_BACKFILL_SCHEDULE: str = "0 8 * * 1-5"
    # 默认跑回测验证过的金融价值+深度价值（style_tag 逗号分隔）
    SCREENER_SCHEDULE_PRESETS: str = "financial,value"

    # --- CORS ---
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]


settings = Settings()
