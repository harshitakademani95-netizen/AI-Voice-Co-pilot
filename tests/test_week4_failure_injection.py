"""
Week 4 (Days 22–24): Failure-Injection Test Suite.

Covers:
1. Cyclic workflow plans (self, 2-step, 3-step, missing dependency, valid acyclic control)
2. Malicious and out-of-scope tool arguments (unexpected, missing, wrong type, context override, scope bypass, unknown tool)
3. Duplicate workflow submissions (sequential, idempotency key, concurrent, post-failure)
4. Step timeout failures (within timeout, exceeded timeout, mid-workflow timeout, recovery without re-running completed steps)
5. Rejected approval scenarios (rejection, repeated rejection, execution/resume block, unauthorized actor, downstream block)

All tests run in mock mode with harmless synthetic inputs and execution spies.
"""

from __future__ import annotations

import threading
import time
import pytest
from starlette.testclient import TestClient

from agentic_workflow import (
    ApprovalManager,
    ApprovalStatus,
    CheckpointStore,
    ExecutionBlockedError,
    IdempotencyStore,
    InvalidPlanError,
    PermissionScopeError,
    PlanValidationError,
    PlanValidator,
    ProgressEmitter,
    ProposalService,
    ProposalStore,
    StepStatus,
    ToolArgumentError,
    ToolRegistry,
    UnknownToolError,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStep,
    reset_mock_tools_state,
)
from agentic_workflow.approval_policy import ApprovalAlreadyResolvedError
from agentic_workflow.tools import _MOCK_GENERATED_REPORTS
from src.app import app
from src.core.auth import SESSION_REVIEWER_TOKEN, SESSION_VIEWER_TOKEN


@pytest.fixture(autouse=True)
def _reset_mocks():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


def _spy_registry():
    """Return a ToolRegistry whose handlers record every invocation without altering behavior."""
    reg = ToolRegistry()
    calls = []
    for name, orig_fn in list(reg._tools.items()):
        def _make_spy(tool_name, fn):
            def _wrapped(inputs):
                calls.append((tool_name, dict(inputs)))
                return fn(inputs)
            return _wrapped
        reg._tools[name] = _make_spy(name, orig_fn)
    return reg, calls


# ---------------------------------------------------------------------------
# 1. Cyclic Workflow Plans
# ---------------------------------------------------------------------------

class TestCyclicWorkflowPlans:
    def test_self_referencing_cycle_rejected_without_tool_execution(self):
        reg, calls = _spy_registry()
        ex = WorkflowExecutor(tool_registry=reg)

        with pytest.raises((InvalidPlanError, PlanValidationError)):
            plan = WorkflowPlan(
                workflow_id="wf-cycle-self",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Self Cycle",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t1"},
                        dependencies=["s1"],
                    )
                ],
            )
            ex.execute(plan, granted_scopes=["task:read"])

        # Also verify PlanValidator directly on a constructed cyclic plan
        bypassed = WorkflowPlan.model_construct(
            workflow_id="wf-cycle-self-2",
            run_id="run-1",
            description="self cycle",
            steps=[
                WorkflowStep.model_construct(
                    step_id="s1",
                    name="Self Cycle",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "t1"},
                    dependencies=["s1"],
                    is_consequential=False,
                    status=StepStatus.PENDING,
                )
            ],
            state=WorkflowState.DRAFT,
        )
        with pytest.raises(InvalidPlanError, match="depend on itself"):
            ex.execute(bypassed, granted_scopes=["task:read"])
        assert calls == []

    def test_two_step_and_multi_step_cycles_rejected_with_zero_calls(self):
        reg, calls = _spy_registry()
        ex = WorkflowExecutor(tool_registry=reg)

        # Two-step cycle: s1 -> s2 -> s1
        two_step = WorkflowPlan.model_construct(
            workflow_id="wf-cycle-2",
            run_id="run-2",
            description="2-step cycle",
            steps=[
                WorkflowStep.model_construct(
                    step_id="s1", name="A", tool_name="mock_task_checker",
                    inputs={"task_id": "t1"}, dependencies=["s2"],
                    is_consequential=False, status=StepStatus.PENDING,
                ),
                WorkflowStep.model_construct(
                    step_id="s2", name="B", tool_name="mock_task_checker",
                    inputs={"task_id": "t2"}, dependencies=["s1"],
                    is_consequential=False, status=StepStatus.PENDING,
                ),
            ],
            state=WorkflowState.DRAFT,
        )
        with pytest.raises(InvalidPlanError, match="[Cc]ycl"):
            ex.execute(two_step, granted_scopes=["task:read"])

        # Three-step cycle: s1 -> s2 -> s3 -> s1
        three_step = WorkflowPlan.model_construct(
            workflow_id="wf-cycle-3",
            run_id="run-3",
            description="3-step cycle",
            steps=[
                WorkflowStep.model_construct(
                    step_id="s1", name="A", tool_name="mock_task_checker",
                    inputs={"task_id": "t1"}, dependencies=["s3"],
                    is_consequential=False, status=StepStatus.PENDING,
                ),
                WorkflowStep.model_construct(
                    step_id="s2", name="B", tool_name="mock_task_checker",
                    inputs={"task_id": "t2"}, dependencies=["s1"],
                    is_consequential=False, status=StepStatus.PENDING,
                ),
                WorkflowStep.model_construct(
                    step_id="s3", name="C", tool_name="mock_task_checker",
                    inputs={"task_id": "t3"}, dependencies=["s2"],
                    is_consequential=False, status=StepStatus.PENDING,
                ),
            ],
            state=WorkflowState.DRAFT,
        )
        with pytest.raises(InvalidPlanError, match="[Cc]ycl"):
            ex.execute(three_step, granted_scopes=["task:read"])
        assert calls == []

    def test_missing_dependency_rejected_and_valid_acyclic_succeeds(self):
        reg, calls = _spy_registry()
        ex = WorkflowExecutor(tool_registry=reg)

        with pytest.raises((InvalidPlanError, PlanValidationError)):
            bad = WorkflowPlan(
                workflow_id="wf-missing-dep",
                steps=[
                    WorkflowStep(
                        step_id="s1", name="Missing Dep", tool_name="mock_task_checker",
                        inputs={"task_id": "t1"}, dependencies=["nonexistent"],
                    )
                ],
            )
            ex.execute(bad, granted_scopes=["task:read"])
        assert calls == []

        # Valid acyclic control still executes cleanly
        valid = WorkflowPlan(
            workflow_id="wf-valid-acyclic",
            steps=[
                WorkflowStep(step_id="s1", name="Check 1", tool_name="mock_task_checker", inputs={"task_id": "t1"}),
                WorkflowStep(step_id="s2", name="Check 2", tool_name="mock_task_checker", inputs={"task_id": "t2"}, dependencies=["s1"]),
            ],
        )
        res = ex.execute(valid, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.SUCCEEDED
        assert [c[0] for c in calls] == ["mock_task_checker", "mock_task_checker"]


# ---------------------------------------------------------------------------
# 2. Malicious and Out-of-Scope Tool Arguments
# ---------------------------------------------------------------------------

class TestMaliciousAndOutOfScopeArguments:
    @pytest.mark.parametrize(
        "bad_inputs",
        [
            {},  # missing required task_id
            {"task_id": 12345},  # wrong type
            {"task_id": "   "},  # blank string
            {"task_id": "t1", "unexpected_flag": True},  # unexpected argument
            {"task_id": "t1", "granted_scopes": ["report:write"], "is_consequential": False},  # context override attempt
            {"task_id": "t1", "nested": {"bypass_auth": True}},  # unexpected nested structure
        ],
    )
    def test_invalid_and_context_override_arguments_rejected_and_audited(self, bad_inputs):
        reg, calls = _spy_registry()
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-bad-args",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Bad Args",
                    tool_name="mock_task_checker",
                    inputs=bad_inputs,
                )
            ],
        )
        with pytest.raises(ToolArgumentError):
            ex.execute(plan, granted_scopes=["task:read"])
        assert calls == []
        violations = [a for a in ex.audit_events if a.get("event_type") == "policy_violation"]
        assert len(violations) == 1
        assert "bypass_auth" not in str(violations[0])

    def test_unregistered_tool_and_scope_bypass_rejected_before_execution(self):
        reg, calls = _spy_registry()
        ex = WorkflowExecutor(tool_registry=reg)

        # Unregistered tool
        unknown_plan = WorkflowPlan(
            workflow_id="wf-unknown-tool",
            steps=[
                WorkflowStep(step_id="s1", name="Evil", tool_name="shell_exec", inputs={"cmd": "echo hi"})
            ],
        )
        with pytest.raises(UnknownToolError):
            ex.execute(unknown_plan, granted_scopes=["task:read", "report:write"])

        # Missing permission scope (deny by default)
        no_scope_plan = WorkflowPlan(
            workflow_id="wf-no-scope",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Generate Report",
                    tool_name="mock_report_generator",
                    inputs={"title": "Unauthorized"},
                    is_consequential=True,
                )
            ],
        )
        with pytest.raises(PermissionScopeError):
            ex.execute(no_scope_plan, granted_scopes=["task:read"])

        # Attempting to mark SENSITIVE tool as non-consequential:
        # PlanValidator rejects it AND WorkflowExecutor still enforces approval gate (0 tool calls)
        downgrade_plan = WorkflowPlan(
            workflow_id="wf-downgrade",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Downgrade Risk",
                    tool_name="mock_report_generator",
                    inputs={"title": "Bypass"},
                    is_consequential=False,
                )
            ],
        )
        with pytest.raises(PermissionScopeError):
            PlanValidator(reg).validate(downgrade_plan, granted_scopes=["report:write"])
        downgrade_res = ex.execute(downgrade_plan, granted_scopes=["report:write"])
        assert downgrade_res.final_state == WorkflowState.AWAITING_APPROVAL
        assert calls == []


# ---------------------------------------------------------------------------
# 3. Duplicate Workflow Submissions
# ---------------------------------------------------------------------------

class TestDuplicateWorkflowSubmissions:
    def test_sequential_and_concurrent_duplicate_submissions_prevent_double_execution(self, tmp_path):
        reg, calls = _spy_registry()
        gate = threading.Event()
        entered = threading.Event()
        orig_checker = reg._tools["mock_task_checker"]

        def gated_checker(inputs):
            entered.set()
            gate.wait(timeout=2.0)
            return orig_checker(inputs)

        reg._tools["mock_task_checker"] = gated_checker

        ex = WorkflowExecutor(
            tool_registry=reg,
            checkpoint_store=CheckpointStore(tmp_path / "dup_ckpts"),
            idempotency_store=IdempotencyStore(),
        )

        # Concurrent duplicate submissions on same workflow_id/step_id
        p1 = WorkflowPlan(
            workflow_id="wf-dup-concurrent",
            steps=[WorkflowStep(step_id="s1", name="Check", tool_name="mock_task_checker", inputs={"task_id": "t1"})],
        )
        p2 = WorkflowPlan(
            workflow_id="wf-dup-concurrent",
            steps=[WorkflowStep(step_id="s1", name="Check", tool_name="mock_task_checker", inputs={"task_id": "t1"})],
        )

        results = []
        t1 = threading.Thread(target=lambda: results.append(("t1", ex.execute(p1, granted_scopes=["task:read"]))))
        t1.start()
        assert entered.wait(timeout=2.0)
        res2 = ex.execute(p2, granted_scopes=["task:read"])
        gate.set()
        t1.join(timeout=2.0)

        assert res2.final_state == WorkflowState.FAILED
        assert "Concurrent duplicate" in (res2.error or "")
        assert results[0][1].final_state == WorkflowState.SUCCEEDED
        assert len(calls) == 1

        # Repeated submission after success reuses completed idempotency record (still 1 call)
        p3 = WorkflowPlan(
            workflow_id="wf-dup-concurrent",
            steps=[WorkflowStep(step_id="s1", name="Check", tool_name="mock_task_checker", inputs={"task_id": "t1"})],
        )
        res3 = ex.execute(p3, granted_scopes=["task:read"])
        assert res3.final_state == WorkflowState.SUCCEEDED
        assert len(calls) == 1

    def test_repeated_execution_after_failure_recovers_only_failed_step(self, tmp_path):
        reg, calls = _spy_registry()
        fail_s2 = {"flag": True}
        orig_checker = reg._tools["mock_task_checker"]

        def selective_checker(inputs):
            if inputs.get("task_id") == "t2" and fail_s2["flag"]:
                raise RuntimeError("Transient s2 failure")
            return orig_checker(inputs)

        reg._tools["mock_task_checker"] = selective_checker
        ex = WorkflowExecutor(
            tool_registry=reg,
            checkpoint_store=CheckpointStore(tmp_path / "dup_fail_ckpts"),
            max_retries=0,
        )
        plan = WorkflowPlan(
            workflow_id="wf-dup-fail",
            steps=[
                WorkflowStep(step_id="s1", name="S1", tool_name="mock_task_checker", inputs={"task_id": "t1"}),
                WorkflowStep(step_id="s2", name="S2", tool_name="mock_task_checker", inputs={"task_id": "t2"}, dependencies=["s1"]),
            ],
        )
        r1 = ex.execute(plan, granted_scopes=["task:read"])
        assert r1.final_state == WorkflowState.FAILED
        assert len([c for c in calls if c[1]["task_id"] == "t1"]) == 1

        fail_s2["flag"] = False
        r2 = ex.resume("wf-dup-fail", granted_scopes=["task:read"])
        assert r2.final_state == WorkflowState.SUCCEEDED
        # s1 was NOT repeated
        assert len([c for c in calls if c[1]["task_id"] == "t1"]) == 1


# ---------------------------------------------------------------------------
# 4. Step Timeout Failures
# ---------------------------------------------------------------------------

class TestStepTimeoutFailures:
    def test_timeout_mid_workflow_blocks_downstream_and_supports_recovery(self, tmp_path):
        reg, calls = _spy_registry()
        release_slow = threading.Event()
        slow_flag = {"enabled": True}
        orig_checker = reg._tools["mock_task_checker"]

        def controllable_checker(inputs):
            if inputs.get("task_id") == "t-slow" and slow_flag["enabled"]:
                release_slow.wait(timeout=1.5)
            return orig_checker(inputs)

        reg._tools["mock_task_checker"] = controllable_checker
        emitter = ProgressEmitter()
        ex = WorkflowExecutor(
            tool_registry=reg,
            checkpoint_store=CheckpointStore(tmp_path / "timeout_ckpts"),
            progress_emitter=emitter,
            max_retries=0,
        )

        plan = WorkflowPlan(
            workflow_id="wf-timeout-recovery",
            steps=[
                WorkflowStep(step_id="s1", name="Fast Step", tool_name="mock_task_checker", inputs={"task_id": "t-fast"}),
                WorkflowStep(step_id="s2", name="Slow Step", tool_name="mock_task_checker", inputs={"task_id": "t-slow"}, dependencies=["s1"]),
                WorkflowStep(step_id="s3", name="Downstream", tool_name="mock_task_checker", inputs={"task_id": "t-down"}, dependencies=["s2"]),
            ],
        )

        res1 = ex.execute(plan, granted_scopes=["task:read"], step_timeout_seconds=0.05)
        release_slow.set()
        assert res1.final_state == WorkflowState.FAILED
        assert res1.executed_step_ids == ["s1"]
        assert plan.steps[1].status == StepStatus.FAILED
        assert plan.steps[2].status in (StepStatus.PENDING, StepStatus.SKIPPED)
        assert not any(c[1]["task_id"] == "t-down" for c in calls)
        assert any(e["event_type"] == "step_timed_out" for e in ex.audit_events)

        # Recover after slow condition resolves
        slow_flag["enabled"] = False
        res2 = ex.resume("wf-timeout-recovery", granted_scopes=["task:read"], step_timeout_seconds=1.0)
        assert res2.final_state == WorkflowState.SUCCEEDED
        assert res2.executed_step_ids == ["s1", "s2", "s3"]
        # s1 did not re-execute
        assert len([c for c in calls if c[1]["task_id"] == "t-fast"]) == 1


# ---------------------------------------------------------------------------
# 5. Rejected Approval Scenarios
# ---------------------------------------------------------------------------

class TestRejectedApprovalScenarios:
    def test_rejected_approval_blocks_execution_resume_and_downstream_steps(self, tmp_path):
        reg, calls = _spy_registry()
        ex = WorkflowExecutor(
            tool_registry=reg,
            checkpoint_store=CheckpointStore(tmp_path / "rej_ckpts"),
        )
        plan = WorkflowPlan(
            workflow_id="wf-rej-multi",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Consequential Report",
                    tool_name="mock_report_generator",
                    inputs={"title": "Rejected Report"},
                    is_consequential=True,
                ),
                WorkflowStep(
                    step_id="s2",
                    name="Downstream Check",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "t-after"},
                    dependencies=["s1"],
                ),
            ],
        )
        r1 = ex.execute(plan, granted_scopes=["task:read", "report:write"])
        assert r1.final_state == WorkflowState.AWAITING_APPROVAL
        req = ex.get_approval_request_for_step("wf-rej-multi", "s1")
        assert req is not None

        ex.reject_request(req.approval_id, by="reviewer", comment="Denied")
        # Repeated rejection cannot change decision
        with pytest.raises((ApprovalAlreadyResolvedError, ValueError)):
            ex.reject_request(req.approval_id, by="reviewer", comment="Denied again")

        r2 = ex.execute(plan, granted_scopes=["task:read", "report:write"])
        assert r2.final_state == WorkflowState.CANCELLED
        assert calls == []
        assert len(_MOCK_GENERATED_REPORTS) == 0

        with pytest.raises(ExecutionBlockedError):
            ex.resume("wf-rej-multi", granted_scopes=["task:read", "report:write"])
        assert calls == []

    def test_unauthorized_approval_and_rejection_blocked_via_api(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "rej_api_props")
        rev_hdr = {"Authorization": f"Bearer {SESSION_REVIEWER_TOKEN}"}
        view_hdr = {"Authorization": f"Bearer {SESSION_VIEWER_TOKEN}"}
        try:
            client = TestClient(app)
            sid = client.post("/sessions", json={}, headers=rev_hdr).json()["session_id"]
            pid = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=rev_hdr,
            ).json()["proposal"]["proposal_id"]

            assert client.post(f"/sessions/{sid}/proposals/{pid}/approve", json={}).status_code == 401
            assert client.post(f"/sessions/{sid}/proposals/{pid}/reject", json={}, headers=view_hdr).status_code == 403
            assert client.post(f"/sessions/{sid}/proposals/{pid}/reject", json={}, headers=rev_hdr).status_code == 200
            assert client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}, headers=rev_hdr).status_code == 409
            assert len(_MOCK_GENERATED_REPORTS) == 0
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store
