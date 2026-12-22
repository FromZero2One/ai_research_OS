# AGENTS.md

Personal AI investment-research assistant. FastAPI backend in `backend/` (Python, uv venv at `backend/.venv`) + Vue 3/Vite frontend in `frontend/`. Full docs: `README.md`, `USAGE.md`, `backend/README.md`, `frontend/README.md` — written in Chinese; keep that when editing them. Progress/known-gaps snapshot: `memory/ai-research-os-session.md`.

## Commands

- **Start (Windows)**: `start-dev.cmd` — docker deps + backend :8000 + frontend :5173 in separate windows. Manual equivalent: `docker compose -f docker/docker-compose.yml up -d` (Postgres :5432, **Redis :6380**, not 6379), then backend, then `cd frontend && npm run dev`.
- **Backend must start from `backend/`** — use `start-dev.cmd`, or `cd backend` then `PYTHONPATH=. uvicorn api.app:app --reload --port 8000`.
- **First run**: deps stack up → `cd backend && PYTHONPATH=. alembic upgrade head` (migrations seed builtin presets; no separate seed script).
- **Tests** (from `backend/`, docker Postgres must be up): `.venv\Scripts\python -m pytest -v`; single file/test: `... pytest tests/test_market.py -k name` (pytest-asyncio `auto` mode — no markers needed). conftest auto-creates the dedicated `airesearch_test` DB (override via `TEST_DATABASE_URL`) and **refuses to run against the dev DB**.
- **Known-failing tests**: none known as of 2026-12-22.
- **Migrations**: from `backend/`, `PYTHONPATH=. alembic upgrade head` / `alembic revision --autogenerate -m "..."`. Linear chain (~40 versions).

## Lint / typecheck debt — important

- **Full `ruff check` and `ruff format --check` fail repo-wide** (~200 errors, ~100 unformatted files — historical debt). Only run ruff on files you touched; never run repo-wide `ruff format` (would create a massive diff).
- mypy scope is deliberately narrow (`core`, `market/domain.py`, `market/repositories.py`) — see `[tool.mypy]` in `backend/pyproject.toml`.
- pre-commit enforces ruff --fix + format on changed files and the scoped mypy: `pre-commit run --files <changed files>`.

## Environment quirks

- Proxy env vars (`ALL_PROXY`, `HTTP(S)_PROXY`) break httpx calls to localhost. `api/app.py` calls `core/proxy_cleanup.clean_proxy_env()` before importing routers; standalone scripts using adapters directly must call it too (or clear the vars — the `ALL_PROXY= all_proxy=` prefix in docs/scripts).
- Config: `core/config.py` (pydantic-settings, reads `backend/.env`). Full variable table in `backend/README.md`.
- Hardcoded `/home/wsm/...` paths (`.env.example`) come from the original Linux dev box — machine-specific. On Windows use `start-dev.cmd` and set real paths in `backend/.env`（`run_dev.sh` 与 Makefile `refresh-market` 死目标已随七次简化删除）。
- **Start uvicorn with `--reload` on Windows**: without it uvicorn picks `ProactorEventLoop` and the process dies on `OSError [WinError 64] Accept failed on a socket` (seen mid-screener-run). `--reload` uses `SelectorEventLoop`. Cost: editing anything under `backend/` restarts the server (kills a running screening run — put throwaway scripts outside `backend/` while a run is in flight).
- Long-running screening runs stuck in `judging` after a crash: `cd backend && .venv\Scripts\python tools\reset_stuck_runs.py --apply` (also fails the `screener_run` task so a restart doesn't auto-retry it).

## Architecture rules

- Modules under `backend/`: market, screener (+ core, api). **Dependencies go up only**: market → screener. 2026-11-24: research/portfolio/ai/dashboard code deleted (DB tables kept); 2026-12-22: company/document/knowledge modules, Qdrant and embedding deps removed (DB schemas dropped; tools archived under `backend/tools/archive/`).
- **Data division**: Market center is the ONLY source of numbers (akshare → PG `market` schema). There is no document/knowledge/RAG layer anymore; all screening decisions are deterministic.
- DI via `core/container.py`; routes get services through `Depends(get_container)`. Errors flow through `core/exceptions.py` handlers (structured JSON: 404/422/409/502/...). Timestamps are UTC ISO-8601 everywhere.
- PostgreSQL: one schema per module (`market`/`screener`/`core`; retired research/portfolio/ai schemas may remain in old DBs but their code is gone). `core.event_log` is a write-once audit trail — never update/delete.
- Screener: fully deterministic (zero LLM, zero embedding); fact checks are financial-only (`cash_coverage`, `pledge_ratio`, `receivable_divergence`, `inventory_divergence`, `goodwill_ratio`). Metric/preset definitions in `screener/seeds.py`; Markdown reports land in `screener/reports/`.
- Backend scheduling: APScheduler jobs in `core/scheduler.py` + in-process background tasks (see `GET /api/v1/scheduler/status`).

## Conventions

- **No auth by design** — single-user local tool; don't add JWT or expose the API publicly. CORS allows `http://localhost:5173` only.
- API prefix is always `/api/v1`; FastAPI docs at http://localhost:8000/docs.
- Frontend data access goes through `src/stores/api.ts` (TanStack Query hooks) — views don't call `fetch` directly. `npm install` depends on `legacy-peer-deps=true` in `frontend/.npmrc` — don't delete it. Typecheck via `npm run build` (`vue-tsc -b` runs first).（OpenAPI 类型生成管线已随七次简化删除，api.ts 为手写接口。）
- Commits: 「主题 + 冒号」风格，正文按件事编号（全局提交规范优先，不写 Conventional Commits），straight to `main`. **No CI** — local ruff/mypy/pytest is the only verification gate.
- Root-level scripts are all archived under `backend/tools/archive/`（七次简化后根目录无一次性脚本）— not part of the app.
