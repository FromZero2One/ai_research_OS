# AI Research OS

> **Screener First, not AI First** — 数据与规则管筛选，全系统零 LLM、零嵌入模型、零向量库。

一个个人价值投资筛选器：行情/财务数据 → 预设量化初筛 → 事实检查确定性判定 → **每日自动产出 Markdown 价值推荐清单（股票 + 理由）**。运行链路纯规则确定性，单轮 ≤2 分钟。

## 文档

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — 架构文档（系统架构、模块清单、Screener 流水线、数据架构、已知缺口）
- **[USAGE.md](USAGE.md)** — 使用手册（启动与停止、功能模块详解、备份恢复、FAQ、完整工作流）
- **[backend/README.md](backend/README.md)** — 后端开发文档（数据库、API、配置、外部数据源、后台任务、测试）
- **[frontend/README.md](frontend/README.md)** — 前端开发文档（技术栈、目录结构、数据层约定）
- **[backend/tools/README.md](backend/tools/README.md)** — 运维 / 采集 / 回测脚本清单
- **[docs/audit/2026-12-22-value-investing-architecture-review.md](docs/audit/2026-12-22-value-investing-architecture-review.md)** — 项目架构审视与优化建议（当前路线图：先简化 → 再优化 → 方法论；含全仓待优化项）
- **[docs/plan/2026-12-22-simplification-batch1.md](docs/plan/2026-12-22-simplification-batch1.md)** — 简化第一批（S1：删除与清理）实施计划
- **[docs/plan/2026-12-23-simplification-batch2.md](docs/plan/2026-12-23-simplification-batch2.md)** — 简化第二批（S2：去重与统一）实施计划
- **[docs/plan/2026-12-23-simplification-batch3.md](docs/plan/2026-12-23-simplification-batch3.md)** — 简化第三批（S3：性能债与正确性）实施计划
- **[memory/ai-research-os-session.md](memory/ai-research-os-session.md)** — 进度与已知缺口快照；历次删减 / 优化记录见 [`memory/archive/ai-research-os-session-changelog.md`](memory/archive/ai-research-os-session-changelog.md)

## Quick Start

**Windows 一键启动（推荐）**：双击项目根目录的 `start-dev.cmd`（依赖栈 docker → 等 Postgres 健康 → `alembic upgrade head` → 后端 :8000 + 前端 :5173 各在独立窗口运行）。首次使用前需完成依赖安装：

```bash
# 1. 启动依赖栈（PostgreSQL :5432 / Redis :6380）
docker compose -f docker/docker-compose.yml up -d

# 2. 安装后端依赖并建表（迁移自动灌入内置预设/指标种子）
cd backend
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
PYTHONPATH=. .venv/bin/python -m alembic upgrade head

# 3. 启动后端（必须从 backend/ 启动；Windows 必须带 --reload，否则 WinError 64）
PYTHONPATH=. .venv/bin/python -m uvicorn api.app:app --reload --port 8000

# 4. 启动前端（另开终端）
cd frontend
npm install   # first time only
npm run dev   # http://localhost:5173
```

> Windows 路径写法、代理注意事项、配置项与更多启动细节见 [USAGE.md](USAGE.md)「服务启动与停止」。全系统零 LLM、零 embedding，无需配置 `OPENAI_API_KEY` / Ollama / Qdrant。
> 运行逻辑、数据流与依赖规则详见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## Security Boundary

> **本项目定位为单用户本地工具，API 默认不启用认证。** 请勿直接暴露到公网。

- CORS 默认仅允许 `http://localhost:5173`，按需在 `.env` 中扩展
- 若未来需要部署到服务器/公网，第一优先级是接入认证并收紧基础设施访问
