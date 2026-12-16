"""
Week 3 Days 15–18 Tests: Checkpoint & Resume, Failed-Step Recovery,
Idempotency Keys, Step-Level Audit Trail, and Progress Events.

All tests run in mock mode only with harmless mock tools.
"""

from __future__ import annotations

import json
import threading
import time
import pytest

from agentic_workflow import (
    AuditEvent,
    CancellationToken,
    CheckpointError,
    CheckpointStore,
    DuplicateExecutionError,
    IdempotencyStatus,
    IdempotencyStore,
    PermissionScopeError,
    ProgressEmitter,
    ProgressEvent,
    RiskLevel,
    StepStatus,
    ToolRegistry,
    ToolSpec,
    WorkflowCheckpoint,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStateMachine,
    WorkflowStep,
    derive_idempotency_key,
    reset_mock_tools_state,
)


@pytest.fixture(autouse=True)
def _reset_tools():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


def _make_registry(step2_func=None, step2_timeout: float = 2.0, step2_retries: int = 0):
    reg = ToolRegistry()
    reg._register(
        ToolSpec(
            name="mock_step_one",
            description="Harmless mock step 1",
            input_requirements={"task_id": {"type": "string"}},
            is_consequential=False,
            risk_level=RiskLevel.INFORMATIONAL,
            idempotent=True,
            timeout_seconds=2.0,
            max_retries=1,
            required_scopes=["task:read"],
        ),
        lambda inputs: {"status": "success", "step": 1, "task_id": inputs["task_id"], "simulated": True},
    )
    reg._register(
        ToolSpec(
            name="mock_step_two",
            description="Harmless mock step 2",
            input_requirements={"task_id": {"type": "string"}},
            is_consequential=False,
            risk_level=RiskLevel.LOW,
            idempotent=True,
            timeout_seconds=step2_timeout,
            max_retries=step2_retries,
            required_scopes=["task:read"],
        ),
        step2_func or (lambda inputs: {"status": "success", "step": 2, "task_id": inputs["task_id"], "simulated": True}),
    )
    return reg


def _make_three_step_plan(workflow_id: str = "wf-w3-001") -> WorkflowPlan:
    return WorkflowPlan(
        workflow_id=workflow_id,
        description="Three-step dependent mock workflow",
        steps=[
            WorkflowStep(
                step_id="s1",
                name="Step One",
                tool_name="mock_step_one",
                inputs={"task_id": "secret-token-123"},
            ),
            WorkflowStep(
                step_id="s2",
                name="Step Two",
                tool_name="mock_step_two",
                inputs={"task_id": "t2"},
                dependencies=["s1"],
            ),
            WorkflowStep(
                step_id="s3",
                name="Step Three",
                tool_name="mock_task_checker",
                inputs={"task_id": "task-audit-101"},
                dependencies=["s2"],
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 1. Checkpoint & Resume + Failed-Step Recovery
# ---------------------------------------------------------------------------

class TestCheckpointAndResume:
    def test_checkpoint_persisted_and_restored_without_rerunning_completed_steps(self, tmp_path):
        s1_calls = [0]
        s2_should_fail = [True]

        reg = _make_registry(
            step2_func=lambda inputs: (
                (_ for _ in ()).throw(RuntimeError("Simulated step 2 failure"))
                if s2_should_fail[0]
                else {"status": "success", "step": 2, "simulated": True}
            )
        )
        orig_s1 = reg._tools["mock_step_one"]

        def counting_s1(inputs):
            s1_calls[0] += 1
            return orig_s1(inputs)

        reg._tools["mock_step_one"] = counting_s1

        ckpt_store = CheckpointStore(tmp_path / "checkpoints")
        ex = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        plan = _make_three_step_plan("wf-ckpt-1")

        # Initial run: s1 succeeds, s2 fails, s3 never runs
        res1 = ex.execute(plan, granted_scopes=["task:read"])
        assert res1.final_state == WorkflowState.FAILED
        assert res1.executed_step_ids == ["s1"]
        assert s1_calls[0] == 1

        # Verify persisted checkpoint fields
        ckpt = ckpt_store.load("wf-ckpt-1")
        assert ckpt is not None
        assert ckpt.workflow_id == "wf-ckpt-1"
        assert ckpt.state == WorkflowState.FAILED
        assert ckpt.completed_step_ids == ["s1"]
        assert ckpt.failed_step_id == "s2"
        assert ckpt.dependency_state["s3"] == "skipped"
        assert "s1" in ckpt.step_outputs
        assert ckpt.dependency_state["s1"] == "completed"
        assert ckpt.dependency_state["s2"] == "failed"
        assert ckpt.idempotency_keys["s1"] == derive_idempotency_key("wf-ckpt-1", "s1")

        # Resolve failure & resume from a fresh executor instance
        s2_should_fail[0] = False
        ex2 = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        res2 = ex2.resume("wf-ckpt-1", granted_scopes=["task:read"])

        assert res2.final_state == WorkflowState.SUCCEEDED
        assert res2.executed_step_ids == ["s1", "s2", "s3"]
        assert s1_calls[0] == 1, "Completed step s1 must NOT be re-executed on resume"

    def test_dependent_step_skipped_if_prerequisite_not_completed(self):
        reg = _make_registry()
        reg._tools["mock_step_one"] = lambda inputs: (_ for _ in ()).throw(RuntimeError("s1 failed"))
        ex = WorkflowExecutor(tool_registry=reg)
        plan = _make_three_step_plan("wf-skip-dep")

        res = ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.FAILED
        assert plan.steps[0].status == StepStatus.FAILED
        assert plan.steps[1].status == StepStatus.SKIPPED
        assert plan.steps[2].status == StepStatus.SKIPPED
        assert any(e["event_type"] == "step_skipped" and e["step_id"] == "s2" for e in res.audit_log)

    def test_interrupted_cancelled_workflow_can_recover(self, tmp_path):
        token = CancellationToken()
        reg = _make_registry()
        orig_s1 = reg._tools["mock_step_one"]

        def cancel_after_s1(inputs):
            token.cancel()
            return orig_s1(inputs)

        reg._tools["mock_step_one"] = cancel_after_s1
        ckpt_store = CheckpointStore(tmp_path / "checkpoints")
        ex = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        plan = _make_three_step_plan("wf-cancel-recover")

        res1 = ex.execute(plan, cancellation_token=token, granted_scopes=["task:read"])
        assert res1.final_state == WorkflowState.CANCELLED
        assert res1.executed_step_ids == ["s1"]

        # Recover without cancelled token
        res2 = ex.resume("wf-cancel-recover", granted_scopes=["task:read"])
        assert res2.final_state == WorkflowState.SUCCEEDED
        assert res2.executed_step_ids == ["s1", "s2", "s3"]

    def test_corrupted_incompatible_and_missing_checkpoints_handled_safely(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "checkpoints")
        ex = WorkflowExecutor(tool_registry=_make_registry(), checkpoint_store=ckpt_store)

        # Missing checkpoint
        with pytest.raises(CheckpointError, match="No checkpoint found"):
            ex.resume("wf-missing", granted_scopes=["task:read"])

        # Corrupted JSON
        bad_file = ckpt_store._path_for("wf-corrupt")
        bad_file.parent.mkdir(parents=True, exist_ok=True)
        bad_file.write_text("{not valid json", encoding="utf-8")
        with pytest.raises(CheckpointError, match="Corrupted"):
            ex.resume("wf-corrupt", granted_scopes=["task:read"])

        # Incompatible version
        bad_ver = ckpt_store._path_for("wf-oldver")
        bad_ver.write_text(json.dumps({"version": 999, "workflow_id": "wf-oldver"}), encoding="utf-8")
        with pytest.raises(CheckpointError, match="Incompatible checkpoint version"):
            ex.resume("wf-oldver", granted_scopes=["task:read"])

        assert any(e["event_type"] == "resume_failed" for e in ex.audit_events)

    def test_resume_revalidates_permission_scopes(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "checkpoints")
        ex = WorkflowExecutor(tool_registry=_make_registry(), checkpoint_store=ckpt_store)
        plan = _make_three_step_plan("wf-reval")
        ex.execute(plan, granted_scopes=["task:read"])

        with pytest.raises(PermissionScopeError):
            ex.resume("wf-reval", granted_scopes=[])
        assert any(e["event_type"] == "resume_failed" for e in ex.audit_events)

    def test_resume_with_retry_failed_step_false_preserves_failure_and_blocks_reexecution(self, tmp_path):
        s2_calls = [0]
        s3_calls = [0]

        def failing_s2(inputs):
            s2_calls[0] += 1
            raise RuntimeError("Persistent step 2 failure")

        reg = _make_registry(step2_func=failing_s2)
        orig_s3 = reg._tools["mock_task_checker"]

        def spy_s3(inputs):
            s3_calls[0] += 1
            return orig_s3(inputs)

        reg._tools["mock_task_checker"] = spy_s3

        ckpt_store = CheckpointStore(tmp_path / "checkpoints")
        ex = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        plan = _make_three_step_plan("wf-no-retry-failed")

        res1 = ex.execute(plan, granted_scopes=["task:read"])
        assert res1.final_state == WorkflowState.FAILED
        assert s2_calls[0] == 1
        assert s3_calls[0] == 0

        # Resume with retry_failed_step=False
        res2 = ex.resume("wf-no-retry-failed", granted_scopes=["task:read"], retry_failed_step=False)
        assert res2.final_state == WorkflowState.FAILED
        assert res2.executed_step_ids == ["s1"]
        assert "s1" in res2.step_outputs
        assert s2_calls[0] == 1, "Failed step s2 must NOT be invoked again when retry_failed_step=False"
        assert s3_calls[0] == 0, "Downstream step s3 must NOT execute"
        ckpt_after = ckpt_store.load("wf-no-retry-failed")
        assert ckpt_after is not None
        assert ckpt_after.dependency_state["s1"] == "completed"
        assert ckpt_after.dependency_state["s2"] == "failed"
        assert ckpt_after.dependency_state["s3"] == "skipped"


# ---------------------------------------------------------------------------
# 2. Idempotency Keys & Duplicate Prevention
# ---------------------------------------------------------------------------

class TestIdempotency:
    def test_deterministic_idempotency_key(self):
        k1 = derive_idempotency_key("wf-123", "step-a")
        k2 = derive_idempotency_key("wf-123", "step-a")
        k3 = derive_idempotency_key("wf-123", "step-b")
        assert k1 == k2
        assert k1 != k3
        assert k1.startswith("idem-")

    def test_repeated_execution_does_not_duplicate_completed_step(self, tmp_path):
        calls = [0]
        reg = _make_registry()
        orig = reg._tools["mock_step_one"]

        def track_s1(inputs):
            calls[0] += 1
            return orig(inputs)

        reg._tools["mock_step_one"] = track_s1
        idem_store = IdempotencyStore()
        ex = WorkflowExecutor(tool_registry=reg, idempotency_store=idem_store)

        plan1 = WorkflowPlan(
            workflow_id="wf-dup-1",
            steps=[WorkflowStep(step_id="s1", name="One", tool_name="mock_step_one", inputs={"task_id": "t1"})],
        )
        res1 = ex.execute(plan1, granted_scopes=["task:read"])
        assert res1.final_state == WorkflowState.SUCCEEDED
        assert calls[0] == 1

        # Re-submit identical logical workflow/step in a fresh DRAFT plan
        plan2 = WorkflowPlan(
            workflow_id="wf-dup-1",
            steps=[WorkflowStep(step_id="s1", name="One", tool_name="mock_step_one", inputs={"task_id": "t1"})],
        )
        res2 = ex.execute(plan2, granted_scopes=["task:read"])
        assert res2.final_state == WorkflowState.SUCCEEDED
        assert calls[0] == 1  # Still 1 — cached output reused
        assert any(e["event_type"] == "idempotency_key_reused" for e in res2.audit_log)
        assert any(e["event_type"] == "duplicate_execution_prevented" for e in res2.audit_log)

    def test_concurrent_duplicate_in_progress_blocked(self):
        started = threading.Event()
        release = threading.Event()
        calls = [0]

        def blocking_step(inputs):
            calls[0] += 1
            started.set()
            release.wait(timeout=2.0)
            return {"status": "success", "simulated": True}

        reg = _make_registry(step2_func=blocking_step)
        idem_store = IdempotencyStore()
        ex1 = WorkflowExecutor(tool_registry=reg, idempotency_store=idem_store)
        ex2 = WorkflowExecutor(tool_registry=reg, idempotency_store=idem_store)

        plan_a = WorkflowPlan(
            workflow_id="wf-conc",
            steps=[WorkflowStep(step_id="s2", name="Two", tool_name="mock_step_two", inputs={"task_id": "t2"})],
        )
        plan_b = WorkflowPlan(
            workflow_id="wf-conc",
            steps=[WorkflowStep(step_id="s2", name="Two", tool_name="mock_step_two", inputs={"task_id": "t2"})],
        )

        t = threading.Thread(target=ex1.execute, args=(plan_a,), kwargs={"granted_scopes": ["task:read"]})
        t.start()
        assert started.wait(timeout=1.0)

        res_b = ex2.execute(plan_b, granted_scopes=["task:read"])
        release.set()
        t.join(timeout=2.0)

        assert res_b.final_state == WorkflowState.FAILED
        assert calls[0] == 1
        assert any(e["event_type"] == "duplicate_execution_prevented" for e in res_b.audit_log)


# ---------------------------------------------------------------------------
# 3. Step-Level Audit Trail
# ---------------------------------------------------------------------------

class TestStepLevelAuditTrail:
    def test_audit_events_cover_lifecycle_and_hide_sensitive_inputs(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "checkpoints")
        ex = WorkflowExecutor(tool_registry=_make_registry(), checkpoint_store=ckpt_store)
        plan = _make_three_step_plan("wf-audit-w3")
        res = ex.execute(plan, granted_scopes=["task:read"])

        assert res.final_state == WorkflowState.SUCCEEDED
        event_types = {e["event_type"] for e in res.audit_log}
        assert {
            "workflow_started",
            "step_scheduled",
            "step_started",
            "step_completed",
            "checkpoint_saved",
        }.issubset(event_types)

        for ev in res.audit_log:
            assert ev["event_id"].startswith("evt-")
            assert ev["correlation_id"] == plan.run_id
            assert "secret-token-123" not in str(ev)

    def test_timeout_and_failure_audit_events_recorded(self):
        def slow_step(inputs):
            time.sleep(0.2)
            return {"status": "success", "simulated": True}

        reg = _make_registry(step2_func=slow_step, step2_timeout=0.05)
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-audit-to",
            steps=[WorkflowStep(step_id="s2", name="Slow", tool_name="mock_step_two", inputs={"task_id": "t2"})],
        )
        res = ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.FAILED
        to_events = [e for e in res.audit_log if e["event_type"] == "step_timeout"]
        assert len(to_events) == 1
        assert to_events[0]["attempt"] == 1
        assert to_events[0]["idempotency_key"] == derive_idempotency_key("wf-audit-to", "s2")


# ---------------------------------------------------------------------------
# 4. Progress Events
# ---------------------------------------------------------------------------

class TestProgressEvents:
    def test_progress_event_order_counts_and_no_duplicate_completion_on_resume(self, tmp_path):
        fail_s2 = [True]
        reg = _make_registry(
            step2_func=lambda inputs: (
                (_ for _ in ()).throw(RuntimeError("fail once"))
                if fail_s2[0]
                else {"status": "success", "simulated": True}
            )
        )
        emitter = ProgressEmitter()
        collected: list[ProgressEvent] = []
        emitter.subscribe(collected.append)

        # Also add a failing listener to prove listener errors do not corrupt execution
        def broken_listener(ev: ProgressEvent) -> None:
            raise RuntimeError("Listener crashed!")

        emitter.subscribe(broken_listener)

        ckpt_store = CheckpointStore(tmp_path / "checkpoints")
        ex = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store, progress_emitter=emitter)
        plan = _make_three_step_plan("wf-prog-1")

        res1 = ex.execute(plan, granted_scopes=["task:read"])
        assert res1.final_state == WorkflowState.FAILED

        fail_s2[0] = False
        res2 = ex.resume("wf-prog-1", granted_scopes=["task:read"])
        assert res2.final_state == WorkflowState.SUCCEEDED

        types = [e.event_type for e in collected]
        assert types[0] == "workflow_started"
        assert "workflow_resumed" in types
        assert types[-2] == "workflow_completed"
        assert types[-1] == "checkpoint_saved"

        # s1 must have only ONE step_completed event across original + resumed runs
        s1_completed = [e for e in collected if e.event_type == "step_completed" and e.step_id == "s1"]
        assert len(s1_completed) == 1
        assert s1_completed[0].completed_steps == 1
        assert s1_completed[0].total_steps == 3
        assert s1_completed[0].progress_percent == 33.33

        # Final workflow_completed has 100%
        wf_done = [e for e in collected if e.event_type == "workflow_completed"]
        assert len(wf_done) == 1
        assert wf_done[0].progress_percent == 100.0
