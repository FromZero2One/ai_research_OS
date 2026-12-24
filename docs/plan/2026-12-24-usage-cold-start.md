# USAGE.md 全新环境冷启动补充（2026-12-24）

目标：让 `USAGE.md` 支撑「新环境从零启动 → 初始化选股数据 → 验收数据完备 → 首次选股」。

## 步骤

- [x] 1. 核对冷启动涉及的实际脚本路径、参数与验收字段（listings / industry / price rebuild / data-quality / freshness / scheduler）
- [x] 2. 在 `USAGE.md` 新增「全新环境从零就绪（首次部署必读）」清单：前置依赖、`.env`、akshare 子进程 venv、启动、数据初始化、验收、冷启动注意点
- [x] 3. 更新 `USAGE.md` 相关章节：Step 5 配置、4.8 数据质量说明、FAQ
- [x] 4. 修正 `backend/README.md` 行业入库脚本旧路径（`tools/` → `scripts/`）
- [x] 5. 通读检查改动、`git diff --check`，汇总改动与未验证项
- [x] 6. 复查后修正：行业脚本补 `PYTHONPATH=.`；`ingest_industry_sina.py` 由 `requests` 改用已有依赖 `httpx`，恢复「新浪补全 + 申万覆盖」双源初始化

## 验证方式

- 文档类改动：对照源码通读检查 + `git diff --check`；不跑 pytest / 回测。
- 不修改代码，不新增依赖，不提交 git（等待用户确认提交信息）。
