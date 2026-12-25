"""数据采集任务执行器（内存实时缓冲 + DB 写穿持久化）。

- ``job``   任务：调用 ``core.scheduler.run_job``，与定时/手动触发共用并发保护。
- ``script`` 任务：用后端虚拟环境 Python 启动子进程（``python -u -X utf8 <script>``），
  合并 stdout/stderr 并实时缓存最近若干行日志；进程退出后记录状态。
- 同一任务同一时间只允许一个运行；不同任务可以并行。
- 运行记录以 ``core.collect_runs`` 为准：开始写 running 行、终态更新行并写
  ``core.event_log``；内存仅保留实时 output 与进程句柄（重启后 DB 仍可查）。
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

from collect import store
from collect.registry import CollectTask, get_task
from core import background
from core.logging import logger

BACKEND_DIR = Path(__file__).resolve().parent.parent

_MAX_OUTPUT_LINES = 400
_MAX_LINE_CHARS = 2000
_MAX_RUNS = 50
_TERMINAL_STATUSES = ("success", "failed", "cancelled", "interrupted")

_runs: dict[str, dict[str, Any]] = {}
_active_by_task: dict[str, str] = {}
# 用 subprocess.Popen + 线程读取，而不是 asyncio 子进程：Windows 下 uvicorn --reload
# 使用 SelectorEventLoop，asyncio.create_subprocess_exec 在该事件循环上不可用。
_procs: dict[str, subprocess.Popen[str]] = {}
_shutting_down = False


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
    return {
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
        "_finalized": False,
        "_started_monotonic": time.monotonic(),
    }


def _register_record(record: dict[str, Any]) -> None:
    _runs[record["id"]] = record
    _active_by_task[record["task_id"]] = record["id"]
    _prune_runs()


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


async def _finalize(
    record: dict[str, Any], status: str, exit_code: int | None, error: str | None
) -> None:
    """终态写入（幂等）：内存记录 + DB 行 + event_log。"""
    if record.get("_finalized"):
        return
    record["_finalized"] = True
    now = datetime.now(UTC)
    started_mono = record.get("_started_monotonic")
    duration_ms = (
        int((time.monotonic() - started_mono) * 1000) if started_mono is not None else None
    )
    record["status"] = status
    record["exit_code"] = exit_code
    record["error"] = error
    record["finished_at"] = now.isoformat()
    record["duration_ms"] = duration_ms
    if _active_by_task.get(record["task_id"]) == record["id"]:
        _active_by_task.pop(record["task_id"], None)
    log_tail = store.truncate_log_tail(record["output"])
    try:
        await store.finalize_run(
            run_id=record["id"],
            task_id=record["task_id"],
            kind=record["kind"],
            status=status,
            finished_at=now,
            duration_ms=duration_ms,
            exit_code=exit_code,
            error_message=error,
            log_tail=log_tail,
            output_truncated=bool(record["output_truncated"]),
        )
    except Exception as e:  # noqa: BLE001 — 终态落库失败只告警，不掩盖内存状态
        logger.warning("Collect run %s finalize DB write failed: %s", record["id"], e)
    logger.info("Collect task %s (%s) finished: %s", record["task_id"], record["id"], status)


async def _execute(task: CollectTask, run_id: str) -> None:
    record = _runs.get(run_id)
    if record is None:
        return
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
        if _shutting_down:
            status, exit_code, error = "interrupted", None, "服务关闭中断"
        else:
            status, exit_code, error = "cancelled", None, "已取消"
        raise
    except Exception as e:  # noqa: BLE001 — 任何异常都要落为失败状态而非吞掉
        message = str(e) or type(e).__name__
        status, exit_code, error = "failed", None, message
        _append_output(record, f"[error] {message}")
        logger.exception("Collect task %s failed unexpectedly: %s", task.id, e)
    finally:
        await _finalize(record, status, exit_code, error)


async def start_task(task_id: str) -> dict[str, Any]:
    """启动采集任务（后台协程），插入 running 行后返回运行记录。"""
    global _shutting_down
    task = get_task(task_id)
    if task is None:
        raise KeyError(task_id)
    if task.kind == "manual":
        raise ValueError("该脚本需按说明在终端手动执行")
    if _shutting_down:
        raise RuntimeError("服务正在关闭，无法启动采集任务")
    active_id = _active_by_task.get(task_id)
    if active_id and _runs.get(active_id, {}).get("status") == "running":
        raise RuntimeError("该任务正在运行中，请等待完成或先取消")
    record = _new_record(task)
    await store.insert_run(
        run_id=record["id"],
        task_id=task.id,
        task_name=task.name,
        kind=task.kind,
        started_at=datetime.fromisoformat(record["started_at"]),
    )
    _register_record(record)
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


async def cancel_run(run_id: str) -> dict[str, Any]:
    """取消正在运行的采集任务。"""
    record = _runs.get(run_id)
    if record is None:
        detail = await store.get_run_detail(run_id)
        if detail is None:
            raise KeyError(run_id)
        raise RuntimeError("该运行已结束，无需取消")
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


async def shutdown(reason: str = "服务关闭中断") -> int:
    """应用关闭：终止所有采集子进程并把运行中记录落为 interrupted。"""
    global _shutting_down
    _shutting_down = True
    count = 0
    for record in list(_runs.values()):
        if record.get("status") != "running":
            continue
        count += 1
        record["_cancel_requested"] = True
        # 先幂等落 interrupted（_finalized 置位），再杀进程：避免子进程退出瞬间
        # _execute 抢先以 cancelled 落库。
        await _finalize(record, "interrupted", None, reason)
        proc = _procs.get(record["id"])
        if proc is not None:
            await asyncio.to_thread(_kill_tree, proc)
    _procs.clear()
    if count:
        logger.info("Collect runner shutdown: %d running task(s) marked interrupted", count)
    return count


async def recover_interrupted_runs() -> list[str]:
    """应用启动：把 DB 中残留 running 行标为 interrupted（委托 store）。"""
    return await store.recover_stale_running()


async def list_tasks() -> list[dict[str, Any]]:
    """任务定义 + 最近一次运行摘要（DB）+ 是否正在运行。"""
    from collect.registry import COLLECT_TASKS

    latest = await store.latest_run_by_task()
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
            "latest_run": last,
            "running": bool(last and last["status"] == "running"),
        }
        result.append(entry)
    return result


async def list_runs(limit: int = 20) -> list[dict[str, Any]]:
    return await store.list_run_summaries(limit)


async def get_run(run_id: str) -> dict[str, Any] | None:
    """实时运行优先读内存 output；历史/重启后从 DB log_tail 恢复。"""
    record = _runs.get(run_id)
    if record is not None:
        return _public(record)
    return await store.get_run_detail(run_id)


def reset_state() -> None:
    """清空内存状态（测试用）；不改写 DB。"""
    global _shutting_down
    _runs.clear()
    _active_by_task.clear()
    _procs.clear()
    _shutting_down = False
