CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Create schemas for each module
CREATE SCHEMA IF NOT EXISTS market;
CREATE SCHEMA IF NOT EXISTS screener;
CREATE SCHEMA IF NOT EXISTS core;
-- ai/research/portfolio 的代码已退役（2026-11-24 删除），DB 里的历史表保留。
