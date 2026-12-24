@echo off
REM AI Research OS one-click start: deps + migrations + backend + frontend
setlocal
set ROOT=%~dp0

echo [1/4] Starting docker deps (Postgres/Redis)...
docker compose -f "%ROOT%docker\docker-compose.yml" up -d
if errorlevel 1 (echo Failed to start docker deps & exit /b 1)

echo       Waiting for Postgres health...
set /a TRIES=0
:wait_pg
set PG_STATUS=
for /f "delims=" %%s in ('docker inspect --format "{{.State.Health.Status}}" airesearch-postgres 2^>nul') do set PG_STATUS=%%s
if /I "%PG_STATUS%"=="healthy" goto pg_ready
set /a TRIES+=1
if %TRIES% GEQ 30 (
    echo Postgres did not become healthy in time. Check: docker logs airesearch-postgres
    exit /b 1
)
timeout /t 2 /nobreak >nul
goto wait_pg

:pg_ready
echo [2/4] Running alembic upgrade head...
pushd "%ROOT%backend"
set PYTHONPATH=.
.venv\Scripts\python.exe -m alembic upgrade head
if errorlevel 1 (
    popd
    echo Migration failed. Fix backend/.env / DB state and retry.
    exit /b 1
)
popd

echo [3/4] Starting backend uvicorn :8000 (new window)...
REM --reload 必须带：Windows 下 uvicorn 不带它用 ProactorEventLoop，
REM 会进程死挂（OSError [WinError 64]）；venv python 保证依赖一致。
start "AI-OS-Backend-8000" cmd /k "cd /d %ROOT%backend && set PYTHONPATH=. && .venv\Scripts\python.exe -X utf8 -m uvicorn api.app:app --host 127.0.0.1 --port 8000 --reload"

echo [4/4] Starting frontend vite :5173 (new window)...
start "AI-OS-Frontend-5173" cmd /k "cd /d %ROOT%frontend && npm run dev"

echo.
echo ================================================
echo   Frontend : http://localhost:5173
echo   Backend  : http://127.0.0.1:8000  (docs at /docs)
echo ================================================
echo Services run in separate windows; close a window to stop it.
echo Deps stay running (stop: docker compose -f docker\docker-compose.yml down)
echo If browser shows nothing yet, wait a few seconds (vite cold start ~5-10s).
pause
endlocal
