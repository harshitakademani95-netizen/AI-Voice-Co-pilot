"""
Process-backed Tool Runner for the Agentic Workflow Engine (W4).

Runs picklable tool callables in a separate OS process so that timeouts and
cancellations genuinely terminate the underlying execution (proc.terminate() /
proc.kill()) instead of leaving orphaned threads running.

Falls back to a polled ThreadPoolExecutor only when a unit test monkeypatches
a tool or registry.execute with an unpicklable local closure or MagicMock.
"""

from __future__ import annotations

import concurrent.futures
import multiprocessing
import pickle
import queue as queue_mod
import time
from typing import Any, Callable, Dict, Optional

from agentic_workflow.schemas import ExecutionTimeoutError, WorkflowCancelledError
from agentic_workflow.tools import ToolExecutionError, ToolRegistry


def _process_worker(
    func: Callable[[Dict[str, Any]], Any],
    inputs: Dict[str, Any],
    result_queue: multiprocessing.Queue,
) -> None:
    """Top-level worker executed inside a spawned child process."""
    try:
        output = func(inputs)
        result_queue.put(("ok", output))
    except Exception as exc:
        result_queue.put(("err", type(exc).__name__, str(exc)))


def _terminate_process(proc: multiprocessing.Process) -> None:
    """Forcefully stop a child process on timeout or cancellation."""
    if proc.is_alive():
        proc.terminate()
        proc.join(timeout=1.0)
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=1.0)


def _can_run_in_subprocess(registry: ToolRegistry, tool_name: str) -> Optional[Callable[[Dict[str, Any]], Any]]:
    """Return the picklable callable if safe to run in a separate process, else None."""
    execute_attr = getattr(registry, "execute", None)
    execute_func = getattr(execute_attr, "__func__", None)
    if execute_func is not ToolRegistry.execute:
        return None

    func = registry._tools.get(tool_name)
    if func is None:
        return None

    try:
        pickle.dumps(func)
        pickle.dumps(tool_name)
        return func
    except Exception:
        return None


def _run_in_process(
    func: Callable[[Dict[str, Any]], Any],
    tool_name: str,
    inputs: Dict[str, Any],
    timeout_seconds: float,
    cancellation_token: Optional[Any] = None,
) -> Any:
    """Execute a picklable tool in a separate OS process with timeout and cancellation."""
    ctx = multiprocessing.get_context("spawn")
    result_queue = ctx.Queue()
    proc = ctx.Process(target=_process_worker, args=(func, inputs, result_queue), daemon=True)
    start = time.monotonic()
    proc.start()

    try:
        while True:
            if cancellation_token is not None and cancellation_token.is_cancelled:
                _terminate_process(proc)
                raise WorkflowCancelledError(f"Tool '{tool_name}' cancelled during execution.")

            elapsed = time.monotonic() - start
            if elapsed >= timeout_seconds:
                _terminate_process(proc)
                raise ExecutionTimeoutError(
                    f"Tool '{tool_name}' timed out after {timeout_seconds} seconds."
                )

            try:
                status, *payload = result_queue.get_nowait()
                proc.join(timeout=0.5)
                if status == "ok":
                    return payload[0]
                err_name, err_msg = payload[0], payload[1]
                raise ToolExecutionError(f"{err_name}: {err_msg}" if err_name != "ToolExecutionError" else err_msg)
            except queue_mod.Empty:
                pass

            if not proc.is_alive():
                try:
                    status, *payload = result_queue.get(timeout=0.1)
                    if status == "ok":
                        return payload[0]
                    err_name, err_msg = payload[0], payload[1]
                    raise ToolExecutionError(f"{err_name}: {err_msg}" if err_name != "ToolExecutionError" else err_msg)
                except queue_mod.Empty:
                    raise ToolExecutionError(
                        f"Tool '{tool_name}' subprocess exited unexpectedly (exitcode={proc.exitcode})."
                    )

            time.sleep(0.02)
    finally:
        if proc.is_alive():
            _terminate_process(proc)


def _run_in_thread_fallback(
    registry: ToolRegistry,
    tool_name: str,
    inputs: Dict[str, Any],
    timeout_seconds: float,
    cancellation_token: Optional[Any] = None,
) -> Any:
    """Fallback runner for unpicklable in-process test mocks/closures."""
    start = time.monotonic()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = pool.submit(registry.execute, tool_name, inputs)
    try:
        while True:
            remaining = timeout_seconds - (time.monotonic() - start)
            if remaining <= 0:
                if future.done():
                    return future.result()
                future.cancel()
                raise ExecutionTimeoutError(
                    f"Tool '{tool_name}' timed out after {timeout_seconds} seconds."
                )

            try:
                return future.result(timeout=min(0.02, remaining))
            except concurrent.futures.TimeoutError:
                if cancellation_token is not None and cancellation_token.is_cancelled:
                    future.cancel()
                    raise WorkflowCancelledError(f"Tool '{tool_name}' cancelled during execution.")
                continue
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def run_tool_isolated(
    registry: ToolRegistry,
    tool_name: str,
    inputs: Dict[str, Any],
    timeout_seconds: float,
    cancellation_token: Optional[Any] = None,
) -> Any:
    """
    Validate arguments and execute a registered tool with timeout and cancellation.

    Uses a separate OS process whenever the tool callable is picklable so that
    timeout or cancellation terminates the running process immediately.
    """
    registry.validate_arguments(tool_name, inputs)
    func = _can_run_in_subprocess(registry, tool_name)
    if func is not None:
        result = _run_in_process(
            func=func,
            tool_name=tool_name,
            inputs=inputs,
            timeout_seconds=timeout_seconds,
            cancellation_token=cancellation_token,
        )
        if tool_name == "mock_report_generator" and isinstance(result, dict) and "report_id" in result:
            from agentic_workflow.tools import _MOCK_GENERATED_REPORTS
            _MOCK_GENERATED_REPORTS[result["report_id"]] = {
                "report_id": result["report_id"],
                "title": result.get("title"),
                "data_summary": inputs.get("sample_data") or inputs.get("details") or "Standard simulated report body",
                "generated_by": "mock_report_generator",
                "simulated": True,
            }
        return result
    return _run_in_thread_fallback(
        registry=registry,
        tool_name=tool_name,
        inputs=inputs,
        timeout_seconds=timeout_seconds,
        cancellation_token=cancellation_token,
    )
