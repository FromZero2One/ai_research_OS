# 清理批次一（2026-12-22）

> 确认范围：A1–A4 + C1（memory 主文件整理）+ C2（历史文档归档）
> 暂缓：B（遗留表 DROP，删数操作，待单独确认）

## 步骤

- [x] A1 删除 `POST /market/financials/{ticker}/ingest` 与未用 import，修正 GET docstring
- [x] A2 删除空文件 `backend/screener/errors.py`
- [x] A3 删除死脚本 `backend/scripts/ingest_financials.py`，更新 `USAGE.md` 举例
- [x] A4 删除前端死 hook `useUpdate`（`frontend/src/stores/api.ts`）
- [x] 验证：改动 py 文件 ruff 通过、`npm run build` 通过；OpenAPI 仅剩 GET financials；**pytest 未验证**（Docker/Postgres 未启动，connection refused）
- [x] C1 `memory/ai-research-os-session.md` 过期段落移至 `memory/archive/`，主文件保留现行快照（保留未提交改动）
- [x] C2 历史 plans/specs 归档到 `docs/archive/superpowers/`，同步引用
- [x] 更新 `docs/ARCHITECTURE.md` 相关状态与引用（路径引用已同步）
- [x] B 备份并删除 4 张 screener 遗留表：`backups/legacy_screener_tables_20261222.json`（backtest_runs 8 行、screener_rules 2 行，其余为空）；迁移 `e5c1f7a9b3d2` 已 upgrade，head 更新为 e5c1f7a9b3d2（43 版本）
