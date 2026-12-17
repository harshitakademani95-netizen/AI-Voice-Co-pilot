"""
Deterministic Replay Harness & Fixture Recorder — Week 4 (Day 25+).

Reuses the canonical WorkflowExecutor, WorkflowPlan, CheckpointStore,
IdempotencyStore, ProgressEmitter, and ToolRegistry without creating a second
execution engine.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
from typing import Any, Dict, List, Optional

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from agentic_workflow.executor import WorkflowExecutor
from agentic_workflow.persistence import CheckpointStore, IdempotencyStore
from agentic_workflow.progress import ProgressEmitter
from agentic_workflow.schemas import WorkflowPlan, WorkflowStep
from agentic_workflow.tools import ToolRegistry
from src.core.security import redact_sensitive_data

SUPPORTED_REPLAY_SCENARIOS = {
    "approve_and_execute",
    "execute_with_failure",
    "execute_pending_approval",
    "reject_and_execute",
    "timeout_then_resume",
    "duplicate_submission",
}


def load_replay_fixture(path: Path) -> Dict[str, Any]:
    """Load and validate a versioned replay fixture JSON file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Replay fixture must be a JSON object.")
    if data.get("schema_version") != "1.0":
        raise ValueError(f"Unsupported replay fixture schema_version: {data.get('schema_version')!r}")
    for required in ("fixture_id", "scenario", "workflow_id", "run_id", "steps", "expected"):
        if required not in data or not data[required]:
            raise ValueError(f"Replay fixture missing required field '{required}'.")
    if data["scenario"] not in SUPPORTED_REPLAY_SCENARIOS:
        raise ValueError(f"Unsupported replay scenario: {data['scenario']!r}")
    return data


def record_workflow_replay(
    plan: WorkflowPlan,
    scenario: str,
    granted_scopes: List[str],
    step_outputs: Dict[str, Any],
    final_state: str,
    approval_status: Optional[str] = None,
    fixture_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Create a deterministic, schema-versioned replay fixture dictionary from a
    completed or controlled workflow execution without secrets or wall-clock state.
    """
    if scenario not in SUPPORTED_REPLAY_SCENARIOS:
        raise ValueError(f"Unsupported replay scenario: {scenario!r}")
    return {
        "schema_version": "1.0",
        "fixture_id": fixture_id or f"recorded-{plan.workflow_id}",
        "description": plan.description or f"Recorded replay fixture for {plan.workflow_id}",
        "scenario": scenario,
        "granted_scopes": list(granted_scopes),
        "workflow_id": plan.workflow_id,
        "run_id": plan.run_id,
        "steps": [
            {
                "step_id": s.step_id,
                "name": s.name,
                "tool_name": s.tool_name,
                "inputs": redact_sensitive_data(dict(s.inputs)),
                "dependencies": list(s.dependencies),
                "is_consequential": bool(s.is_consequential),
            }
            for s in plan.steps
        ],
        "deterministic_responses": {
            sid: redact_sensitive_data(dict(out) if isinstance(out, dict) else out)
            for sid, out in step_outputs.items()
        },
        "expected": {
            "final_state": final_state,
            "step_statuses": {s.step_id: s.status.value for s in plan.steps},
            "approval_status": approval_status,
        },
    }


def run_replay_fixture(fixture: Dict[str, Any], work_dir: Path) -> Dict[str, Any]:
    """
    Execute a loaded replay fixture deterministically using the canonical
    WorkflowExecutor and isolated temporary persistence.
    """
    registry = ToolRegistry()
    responses: Dict[str, Any] = dict(fixture.get("deterministic_responses") or {})
    fail_steps = set(fixture.get("simulate_failure_steps") or [])
    timeout_steps = set(fixture.get("simulate_timeout_steps") or [])
    call_counts: Dict[str, int] = {}
    release_timeout = threading.Event()
    timeout_triggered = {"done": False}

    step_by_inputs: Dict[str, str] = {
        json.dumps(s.get("inputs", {}), sort_keys=True): s["step_id"]
        for s in fixture["steps"]
    }

    for tool_name in list(registry._tools.keys()):
        orig_fn = registry._tools[tool_name]

        def _make_handler(fn):
            def _handler(inputs: Dict[str, Any]) -> Dict[str, Any]:
                key = json.dumps(inputs, sort_keys=True)
                sid = step_by_inputs.get(key, "unknown")
                call_counts[sid] = call_counts.get(sid, 0) + 1
                if sid in fail_steps:
                    raise RuntimeError(f"Deterministic replay failure on step '{sid}'")
                if sid in timeout_steps and not timeout_triggered["done"]:
                    timeout_triggered["done"] = True
                    release_timeout.wait(timeout=1.5)
                if sid in responses:
                    return dict(responses[sid])
                return fn(inputs)
            return _handler

        registry._tools[tool_name] = _make_handler(orig_fn)

    emitter = ProgressEmitter()
    executor = WorkflowExecutor(
        tool_registry=registry,
        checkpoint_store=CheckpointStore(Path(work_dir) / "checkpoints"),
        idempotency_store=IdempotencyStore(),
        progress_emitter=emitter,
        max_retries=0,
    )

    steps = [WorkflowStep(**s) for s in fixture["steps"]]
    plan = WorkflowPlan(
        workflow_id=fixture["workflow_id"],
        run_id=fixture["run_id"],
        description=fixture.get("description", ""),
        steps=steps,
    )
    scopes: List[str] = list(fixture.get("granted_scopes") or [])
    scenario = fixture["scenario"]

    approval_status = None
    if scenario == "approve_and_execute":
        res = executor.execute(plan, granted_scopes=scopes)
        if res.final_state.value == "awaiting_approval":
            for s in plan.steps:
                req = executor.get_approval_request_for_step(plan.workflow_id, s.step_id, run_id=plan.run_id)
                if req:
                    executor.approve_request(req.approval_id, by="replay-reviewer")
                    approval_status = req.status.value
            res = executor.execute(plan, granted_scopes=scopes)
    elif scenario == "execute_with_failure":
        res = executor.execute(plan, granted_scopes=scopes)
    elif scenario == "execute_pending_approval":
        res = executor.execute(plan, granted_scopes=scopes)
        req = executor.get_approval_request_for_step(plan.workflow_id, plan.steps[0].step_id, run_id=plan.run_id)
        approval_status = req.status.value if req else None
    elif scenario == "reject_and_execute":
        res = executor.execute(plan, granted_scopes=scopes)
        req = executor.get_approval_request_for_step(plan.workflow_id, plan.steps[0].step_id, run_id=plan.run_id)
        if req:
            executor.reject_request(req.approval_id, by="replay-reviewer", comment="Replay rejection")
            approval_status = req.status.value
        res = executor.execute(plan, granted_scopes=scopes)
    elif scenario == "timeout_then_resume":
        res_fail = executor.execute(plan, granted_scopes=scopes, step_timeout_seconds=0.05)
        release_timeout.set()
        assert res_fail.final_state.value == "failed"
        res = executor.resume(plan.workflow_id, granted_scopes=scopes, step_timeout_seconds=1.0)
    elif scenario == "duplicate_submission":
        res1 = executor.execute(plan, granted_scopes=scopes)
        assert res1.final_state.value == "succeeded"
        plan_dup = WorkflowPlan(
            workflow_id=fixture["workflow_id"],
            run_id=fixture["run_id"],
            description=fixture.get("description", ""),
            steps=[WorkflowStep(**s) for s in fixture["steps"]],
        )
        res = executor.execute(plan_dup, granted_scopes=scopes)
    else:
        raise ValueError(f"Unhandled scenario: {scenario}")

    final_plan = plan
    if scenario == "timeout_then_resume":
        ckpt = executor.get_checkpoint(plan.workflow_id)
        if ckpt is not None:
            final_plan = ckpt.plan

    return {
        "final_state": res.final_state.value,
        "step_order": [s.step_id for s in final_plan.steps],
        "step_statuses": {s.step_id: s.status.value for s in final_plan.steps},
        "executed_step_ids": list(res.executed_step_ids),
        "outputs": dict(res.step_outputs),
        "approval_status": approval_status,
        "audit_event_types": [
            a["event_type"] for a in executor.audit_events if a.get("workflow_id") == plan.workflow_id
        ],
        "progress_event_types": [
            e.event_type for e in emitter.get_events(plan.workflow_id)
        ],
        "call_counts": call_counts,
    }
