"""数据采集任务执行器（进程内状态机，不落库）。

- ``job``   任务：调用 ``core.scheduler.run_job``，与定时/手动触发共用并发保护。
- ``script`` 任务：用后端虚拟环境 Python 启动子进程（``python -u -X utf8 <script>``），
  合并 stdout/stderr 并实时缓存最近若干行日志；进程退出后记录状态。
- 同一任务同一时间只允许一个运行；不同任务可以并行。
- 状态与日志只在内存中保留（后端重启即清空），最近 ``_MAX_RUNS`` 条运行记录滚动淘汰。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from collect.registry import CollectTask, get_task
from core import background
from core.logging import logger

BACKEND_DIR = Path(__file__).resolve().parent.parent

_MAX_OUTPUT_LINES = 400
_MAX_LINE_CHARS = 2000
_MAX_RUNS = 50
_TERMINAL_STATUSES = ("success", "failed", "cancelled")

_runs: dict[str, dict[str, Any]] = {}
_active_by_task: dict[str, str] = {}
# 用 subprocess.Popen + 线程读取，而不是 asyncio 子进程：Windows 下 uvicorn --reload
# 使用 SelectorEventLoop，asyncio.create_subprocess_exec 在该事件循环上不可用。
_procs: dict[str, subprocess.Popen[str]] = {}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _append_output(record: dict[str, Any], line: str) -> None:
    text = line.rstrip("\r\n")
    if len(text) > _MAX_LINE_CHARS:
        text = text[:_MAX_LINE_CHARS] + " …(截断)"
    output: list[str] = record["output"]
    output.append(text)
    if len(output) > _MAX_OUTPUT_LINES:
        del output[: len(output) - _MAX_OUTPUT_LINES]
        record["output_truncated"] = True


def _prune_runs() -> None:
    if len(_runs) <= _MAX_RUNS:
        return
    for run_id in list(_runs):
        if len(_runs) <= _MAX_RUNS:
            break
        if _runs[run_id]["status"] in _TERMINAL_STATUSES:
            del _runs[run_id]


def _new_record(task: CollectTask) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": uuid.uuid4().hex,
        "task_id": task.id,
        "task_name": task.name,
        "kind": task.kind,
        "status": "running",
        "started_at": _now_iso(),
        "finished_at": None,
        "duration_ms": None,
        "exit_code": None,
        "error": None,
        "output": [],
        "output_truncated": False,
        "_cancel_requested": False,
    }
    _runs[record["id"]] = record
    _active_by_task[task.id] = record["id"]
    _prune_runs()
    return record


def _public(record: dict[str, Any], *, include_output: bool = True) -> dict[str, Any]:
    data = {k: v for k, v in record.items() if not k.startswith("_") and k != "output"}
    if include_output:
        data["output"] = list(record["output"])
    return data


def _build_env() -> dict[str, str]:
    env = os.environ.copy()
    backend = str(BACKEND_DIR)
    env["PYTHONPATH"] = backend + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # scripts/ 下的脚本直接读 PG_* 环境变量；从 DATABASE_URL 推导，避免依赖默认值
    try:
        from sqlalchemy.engine import make_url

        from core.config import settings

        url = make_url(settings.DATABASE_URL)
        if url.host:
            env["PG_HOST"] = url.host
        if url.port:
            env["PG_PORT"] = str(url.port)
        if url.database:
            env["PG_DB"] = url.database
        if url.username:
            env["PG_USER"] = url.username
        if url.password:
            env["PG_PASSWORD"] = str(url.password)
    except Exception as e:  # noqa: BLE001 — 推导失败时回退脚本自身默认值
        logger.warning("Failed to derive PG_* env for collect script: %s", e)
    return env


async def _run_job_task(
    task: CollectTask, record: dict[str, Any]
) -> tuple[str, int | None, str | None]:
    from core.scheduler import run_job

    _append_output(record, f"[job] 开始执行调度任务：{task.target}")
    result = await run_job(task.target)
    status = result.get("status")
    if status == "ok":
        summary = json.dumps(result.get("result"), ensure_ascii=False, default=str)
        _append_output(record, f"[job] 完成：{summary}")
        return "success", 0, None
    message = result.get("message") or f"调度任务返回状态: {status}"
    _append_output(record, f"[job] 失败：{message}")
    return "failed", 1, str(message)


async def _run_script_task(
    task: CollectTask, record: dict[str, Any], run_id: str
) -> tuple[str, int | None, str | None]:
    script_path = BACKEND_DIR / task.target
    if not script_path.is_file():
        return "failed", None, f"脚本不存在: {task.target}"
    cmd = [sys.executable, "-u", "-X", "utf8", str(script_path), *task.args]
    _append_output(record, "$ " + " ".join([task.target, *task.args]))
    loop = asyncio.get_running_loop()
    try:
        proc = await loop.run_in_executor(
            None,
            lambda: subprocess.Popen(
                cmd,
                cwd=str(BACKEND_DIR),
                env=_build_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            ),
        )
    except OSError as e:
        return "failed", None, f"启动脚本失败: {e}"
    _procs[run_id] = proc

    def _pump_output() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                loop.call_soon_threadsafe(_append_output, record, line)
        except Exception as e:  # noqa: BLE001 — 读取线程异常写入日志并退出
            loop.call_soon_threadsafe(_append_output, record, f"[output reader error] {e}")

    reader = threading.Thread(target=_pump_output, name=f"collect-{task.id}", daemon=True)
    reader.start()
    try:
        exit_code = await loop.run_in_executor(None, proc.wait)
        await loop.run_in_executor(None, reader.join, 3)
    finally:
        _procs.pop(run_id, None)
    if record["_cancel_requested"]:
        return "cancelled", exit_code, "已取消"
    if exit_code == 0:
        return "success", 0, None
    return "failed", exit_code, f"脚本退出码 {exit_code}"


async def _execute(task: CollectTask, run_id: str) -> None:
    record = _runs.get(run_id)
    if record is None:
        return
    started = time.monotonic()
    status, exit_code, error = "failed", None, "未知错误"
    try:
        if task.kind == "job":
            status, exit_code, error = await _run_job_task(task, record)
        elif task.kind == "script":
            status, exit_code, error = await _run_script_task(task, record, run_id)
        else:
            error = "该任务需手动执行"
            _append_output(record, f"[manual] {error}")
    except asyncio.CancelledError:
        status, exit_code, error = "cancelled", None, "已取消"
        raise
    except Exception as e:  # noqa: BLE001 — 任何异常都要落为失败状态而非吞掉
        message = str(e) or type(e).__name__
        status, exit_code, error = "failed", None, message
        _append_output(record, f"[error] {message}")
        logger.exception("Collect task %s failed unexpectedly: %s", task.id, e)
    finally:
        record["status"] = status
        record["exit_code"] = exit_code
        record["error"] = error
        record["finished_at"] = _now_iso()
        record["duration_ms"] = int((time.monotonic() - started) * 1000)
        if _active_by_task.get(task.id) == run_id:
            _active_by_task.pop(task.id, None)
        logger.info("Collect task %s (%s) finished: %s", task.id, run_id, status)


def start_task(task_id: str) -> dict[str, Any]:
    """启动采集任务（后台协程），返回运行记录。"""
    task = get_task(task_id)
    if task is None:
        raise KeyError(task_id)
    if task.kind == "manual":
        raise ValueError("该脚本需按说明在终端手动执行")
    active_id = _active_by_task.get(task_id)
    if active_id and _runs.get(active_id, {}).get("status") == "running":
        raise RuntimeError("该任务正在运行中，请等待完成或先取消")
    record = _new_record(task)
    background.spawn_bg(_execute(task, record["id"]))
    return _public(record)


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        else:
            proc.terminate()
    except Exception as e:  # noqa: BLE001
        logger.warning("Failed to kill collect process %s: %s", proc.pid, e)


def cancel_run(run_id: str) -> dict[str, Any]:
    """取消正在运行的采集任务。"""
    record = _runs.get(run_id)
    if record is None:
        raise KeyError(run_id)
    if record["status"] != "running":
        raise RuntimeError("该运行已结束，无需取消")
    if record["kind"] == "job":
        raise RuntimeError("调度任务运行中无法中断，请等待完成")
    record["_cancel_requested"] = True
    proc = _procs.get(run_id)
    if proc is not None:
        threading.Thread(
            target=_kill_tree, args=(proc,), name="collect-cancel", daemon=True
        ).start()
    return _public(record)


def list_tasks() -> list[dict[str, Any]]:
    """任务定义 + 最近一次运行摘要 + 是否正在运行。"""
    from collect.registry import COLLECT_TASKS

    latest: dict[str, dict[str, Any]] = {}
    for record in reversed(_runs.values()):
        latest.setdefault(record["task_id"], record)
    result: list[dict[str, Any]] = []
    for task in COLLECT_TASKS:
        last = latest.get(task.id)
        entry = {
            "id": task.id,
            "name": task.name,
            "category": task.category,
            "description": task.description,
            "kind": task.kind,
            "target": task.target,
            "args": list(task.args),
            "table": task.table,
            "long_running": task.long_running,
            "manual_commands": list(task.manual_commands),
            "latest_run": _public(last, include_output=False) if last else None,
            "running": bool(last and last["status"] == "running"),
        }
        result.append(entry)
    return result


def list_runs(limit: int = 20) -> list[dict[str, Any]]:
    records = list(_runs.values())[::-1]
    return [_public(r, include_output=False) for r in records[:limit]]


def get_run(run_id: str) -> dict[str, Any] | None:
    record = _runs.get(run_id)
    return _public(record) if record else None


def reset_state() -> None:
    """清空内存状态（测试用）。"""
    _runs.clear()
    _active_by_task.clear()
    _procs.clear()
