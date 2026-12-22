"""Application configuration via pydantic-settings."""

from __future__ import annotations

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- App ---
    APP_NAME: str = "AI Research OS"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENV: Literal["development", "staging", "production"] = "development"

    # --- Database ---
    DATABASE_URL: str = "postgresql+asyncpg://airesearch:airesearch_dev@127.0.0.1:5432/airesearch"
    DATABASE_ECHO: bool = False
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    # --- Redis ---
    REDIS_URL: str = "redis://127.0.0.1:6380/0"  # docker-compose exposes 6380→6379
    REDIS_TTL: int = 3600

    # --- Market ---
    AKSHARE_ENABLED: bool = True
    YFINANCE_ENABLED: bool = True

    # --- External data sources (machine-specific, override in .env) ---
    # Directory of the akshare_mcp venv used for the subprocess data layer.
    AKSHARE_MCP_DIR: str = "/home/wsm/codes/akshare_mcp"
    # Optional cloud MCP endpoint (fallback layer). Empty disables the layer.
    AKSHARE_CLOUD_MCP_URL: str = ""
    # Backtest: external read-only MySQL for historical qfq daily bars
    # (mysql+pymysql://user:pass@host:3306/db). Empty disables the source.
    BACKTEST_MYSQL_URL: str = ""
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
    MARKET_DATA_SCHEDULE: str = "0 18 * * 1-5"  # Weekdays 18:00 (after close, same-day bars)
    FINANCIAL_DATA_SCHEDULE: str = "15 3 * * 1-5"  # Weekdays 3:15am (market-wide financials)
    SCREENER_SCHEDULE: str = "30 16 * * 1-5"  # Weekdays 4:30pm after close
    # 前瞻跟踪回填：推荐收益到期计算（盘前跑，避开收盘后的数据同步窗口）
    OUTCOMES_BACKFILL_SCHEDULE: str = "0 8 * * 1-5"
    # 质押快照刷新：工作日盘前灌一次全市场质押数据（T8，幂等先删再插）
    PLEDGE_SNAPSHOT_SCHEDULE: str = "30 8 * * 1-5"
    # 默认跑回测验证过的金融价值+深度价值（style_tag 逗号分隔）
    SCREENER_SCHEDULE_PRESETS: str = "financial,value"
    EVENT_LOG_RETENTION_DAYS: int = 90  # event_log 无自动清理；手动/运维处理

    # --- CORS ---
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]


settings = Settings()
