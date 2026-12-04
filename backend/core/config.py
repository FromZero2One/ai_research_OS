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

    # --- Vector Store ---
    QDRANT_HOST: str = "127.0.0.1"
    QDRANT_PORT: int = 6333
    QDRANT_PREFER_GRPC: bool = True
    QDRANT_COLLECTION: str = "documents"
    EMBEDDING_PROVIDER: str = "ollama"
    EMBEDDING_MODEL: str = "BAAI/bge-m3"
    EMBEDDING_DIMENSION: int = 1024  # BGE-M3 (default Ollama embedding model)
    EMBEDDING_DEVICE: str = "cpu"
    EMBEDDING_PREWARM: bool = True  # pre-warm the embedding model at startup (set False in tests)

    # --- Embedding (Ollama) ---
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_EMBEDDING_MODEL: str = "nomic-embed-text"

    # --- Redis ---
    REDIS_URL: str = "redis://127.0.0.1:6380/0"  # docker-compose exposes 6380→6379
    REDIS_TTL: int = 3600

    # --- Document ---
    UPLOAD_DIR: str = "data/uploads"
    MAX_UPLOAD_SIZE_MB: int = 50
    CHUNK_SIZE: int = 512
    CHUNK_OVERLAP: int = 64
    # Hard safety valve for the in-memory BM25 corpus (0 = unlimited).
    # Unlike the old hard-coded 10000 cap, hitting this logs a warning
    # instead of silently truncating the search index.
    BM25_MAX_CHUNKS: int = 0

    # BM25 语料缓存 TTL（秒）：过期才在请求内重建索引（十秒级）。
    # 单用户工具语料每天最多变几次，30 分钟足够；太短会导致高频请求反复重建。
    KNOWLEDGE_BM25_TTL: int = 1800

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
