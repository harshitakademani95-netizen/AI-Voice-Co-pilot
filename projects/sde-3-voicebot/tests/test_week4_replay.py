"""
Week 4 (Day 25): Deterministic Replay Fixtures & Reproducibility Tests.

Uses the production replay harness in agentic_workflow/replay.py to replay
versioned JSON workflow fixtures and verify deterministic recording.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from agentic_workflow import (
    ToolRegistry,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStep,
    load_replay_fixture,
    record_workflow_replay,
    reset_mock_tools_state,
    run_replay_fixture,
)
from agentic_workflow.schemas import PlanValidationError

REPLAY_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "replay"


@pytest.fixture(autouse=True)
def _reset_mocks():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


ALL_FIXTURE_PATHS = sorted(REPLAY_FIXTURES_DIR.glob("*.json"))


@pytest.mark.parametrize("fixture_path", ALL_FIXTURE_PATHS, ids=lambda p: p.stem)
def test_replay_fixture_is_deterministic_across_multiple_runs(fixture_path: Path, tmp_path: Path):
    fixture = load_replay_fixture(fixture_path)

    run1 = run_replay_fixture(fixture, tmp_path / "run1")
    reset_mock_tools_state()
    run2 = run_replay_fixture(fixture, tmp_path / "run2")

    assert run1 == run2
    expected = fixture["expected"]
    assert run1["final_state"] == expected["final_state"]
    assert run1["step_statuses"] == expected["step_statuses"]
    assert run1["approval_status"] == expected["approval_status"]

    if fixture["scenario"] == "duplicate_submission":
        assert run1["call_counts"].get("s1") == 1


def test_record_workflow_replay_produces_reproducible_fixture(tmp_path: Path):
    ex = WorkflowExecutor(tool_registry=ToolRegistry())
    plan = WorkflowPlan(
        workflow_id="wf-record-1",
        run_id="run-record-1",
        description="Recorded informational check",
        steps=[
            WorkflowStep(
                step_id="s1",
                name="Check Task",
                tool_name="mock_task_checker",
                inputs={"task_id": "task-audit-101"},
            )
        ],
    )
    res = ex.execute(plan, granted_scopes=["task:read"])
    assert res.final_state == WorkflowState.SUCCEEDED

    recorded = record_workflow_replay(
        plan=plan,
        scenario="approve_and_execute",
        granted_scopes=["task:read"],
        step_outputs=res.step_outputs,
        final_state=res.final_state.value,
        approval_status=None,
    )
    fixture_file = tmp_path / "recorded.json"
    fixture_file.write_text(json.dumps(recorded), encoding="utf-8")

    loaded = load_replay_fixture(fixture_file)
    replayed = run_replay_fixture(loaded, tmp_path / "replay_out")
    assert replayed["final_state"] == "succeeded"
    assert replayed["outputs"] == res.step_outputs


def test_invalid_or_incompatible_replay_fixtures_rejected(tmp_path: Path):
    bad_version = tmp_path / "bad_version.json"
    bad_version.write_text(json.dumps({"schema_version": "9.9"}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        load_replay_fixture(bad_version)

    unknown_tool_fixture = {
        "schema_version": "1.0",
        "fixture_id": "bad-tool",
        "scenario": "execute_with_failure",
        "granted_scopes": ["task:read"],
        "workflow_id": "wf-bad-tool",
        "run_id": "run-bad-tool",
        "steps": [
            {"step_id": "s1", "name": "Bad", "tool_name": "unregistered_tool", "inputs": {}}
        ],
        "expected": {"final_state": "failed"},
    }
    with pytest.raises(PlanValidationError):
        run_replay_fixture(unknown_tool_fixture, tmp_path / "bad_tool_run")


def test_record_workflow_replay_redacts_sensitive_inputs_and_outputs(tmp_path: Path):
    plan = WorkflowPlan(
        workflow_id="wf-record-redact",
        run_id="run-record-redact",
        description="Redaction check",
        steps=[
            WorkflowStep(
                step_id="s1",
                name="Check Task",
                tool_name="mock_task_checker",
                inputs={
                    "task_id": "task-audit-101",
                    "api_key": "sk-secretkey123456789012345",
                    "password": "super-secret-password",
                },
            )
        ],
    )
    step_outputs = {
        "s1": {
            "status": "success",
            "task_id": "task-audit-101",
            "auth_token": "Bearer secret-token-abc",
            "note": "sk-abcdefghijklmnop123456",
        }
    }

    recorded = record_workflow_replay(
        plan=plan,
        scenario="approve_and_execute",
        granted_scopes=["task:read"],
        step_outputs=step_outputs,
        final_state="succeeded",
    )
    serialized = json.dumps(recorded)
    assert "sk-secretkey123456789012345" not in serialized
    assert "super-secret-password" not in serialized
    assert "secret-token-abc" not in serialized
    assert "sk-abcdefghijklmnop123456" not in serialized
    assert recorded["steps"][0]["inputs"]["api_key"] == "[REDACTED]"
    assert recorded["steps"][0]["inputs"]["password"] == "[REDACTED]"
    assert recorded["steps"][0]["inputs"]["task_id"] == "task-audit-101"
    assert recorded["deterministic_responses"]["s1"]["auth_token"] == "[REDACTED]"
    assert recorded["deterministic_responses"]["s1"]["status"] == "success"
