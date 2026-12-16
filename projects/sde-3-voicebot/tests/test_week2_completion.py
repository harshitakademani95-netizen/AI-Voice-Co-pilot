"""
Week 2 Completion Tests — Consolidated Executor, ToolSpec Policies, Cycle Detection,
Approval/Audit Hardening, and Tool Registry Permissions.

All tests run in mock mode only with harmless mock tools.
"""

from __future__ import annotations

import threading
import time
import pytest

from agentic_workflow import (
    ApprovalManager,
    ApprovalStatus,
    AuditEvent,
    CancellationToken,
    InvalidPlanError,
    PermissionScopeError,
    PlanValidationError,
    PlanValidator,
    RiskLevel,
    SafeExecutor,
    StepStatus,
    ToolArgumentError,
    ToolRegistry,
    ToolSpec,
    UnknownToolError,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStateMachine,
    WorkflowStep,
    reset_mock_tools_state,
)
from agentic_workflow.executor import CancellationToken as ExecCancelToken
from agentic_workflow.safe_executor import CancellationToken as SafeCancelToken
from agentic_workflow.tools import InvalidArgumentsError, ToolExecutionError


@pytest.fixture(autouse=True)
def _reset_state():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


def _make_custom_registry(
    *,
    name: str = "mock_custom_tool",
    idempotent: bool = True,
    timeout_seconds: float = 1.0,
    max_retries: int = 2,
    is_consequential: bool = False,
    risk_level: RiskLevel = RiskLevel.INFORMATIONAL,
    required_scopes: list[str] | None = None,
    func=None,
) -> ToolRegistry:
    reg = ToolRegistry()
    spec = ToolSpec(
        name=name,
        description="Harmless test mock tool",
        input_requirements={"task_id": {"type": "string"}},
        is_consequential=is_consequential,
        risk_level=risk_level,
        idempotent=idempotent,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        required_scopes=required_scopes or ["task:read"],
    )
    reg._register(spec, func or (lambda inputs: {"status": "success", "simulated": True}))
    return reg


# ---------------------------------------------------------------------------
# Phase 2: Consolidation checks
# ---------------------------------------------------------------------------

class TestConsolidation:
    def test_single_canonical_cancellation_token(self):
        assert ExecCancelToken is SafeCancelToken

    def test_safe_executor_is_canonical_workflow_executor(self):
        assert issubclass(SafeExecutor, WorkflowExecutor)

    def test_approval_manager_audit_uses_canonical_audit_event(self):
        mgr = ApprovalManager()
        req = mgr.create_request(
            workflow_id="wf-1",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "Test"},
            reason="Test approval",
        )
        mgr.approve(req.approval_id, by="Reviewer", comment="Looks good")
        log = mgr.get_audit_log()
        assert len(log) == 2
        assert all(isinstance(e, AuditEvent) for e in log)


# ---------------------------------------------------------------------------
# Phase 3: Per-tool ToolSpec execution policies
# ---------------------------------------------------------------------------

class TestToolSpecExecutionPolicies:
    def test_idempotent_tool_with_retryable_failure(self):
        calls = [0]

        def flaky(inputs):
            calls[0] += 1
            if calls[0] < 2:
                raise RuntimeError("transient")
            return {"status": "success", "simulated": True}

        reg = _make_custom_registry(idempotent=True, max_retries=2, func=flaky)
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-idem",
            steps=[WorkflowStep(step_id="s1", name="Flaky", tool_name="mock_custom_tool", inputs={"task_id": "t1"})],
        )
        res = ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.SUCCEEDED
        assert calls[0] == 2

    def test_non_idempotent_tool_must_not_be_retried(self):
        calls = [0]

        def fail_once(inputs):
            calls[0] += 1
            raise RuntimeError("boom")

        # Even if max_retries=3 is set on spec and executor, idempotent=False forbids retries
        reg = _make_custom_registry(idempotent=False, max_retries=3, func=fail_once)
        ex = WorkflowExecutor(tool_registry=reg, max_retries=3)
        plan = WorkflowPlan(
            workflow_id="wf-non-idem",
            steps=[WorkflowStep(step_id="s1", name="Fail", tool_name="mock_custom_tool", inputs={"task_id": "t1"})],
        )
        res = ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.FAILED
        assert calls[0] == 1

    def test_tool_specific_timeout_is_respected(self):
        def slow_tool(inputs):
            time.sleep(0.3)
            return {"status": "success", "simulated": True}

        reg = _make_custom_registry(idempotent=False, timeout_seconds=0.05, func=slow_tool)
        # No global timeout passed — must use spec.timeout_seconds (0.05s)
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-timeout-spec",
            steps=[WorkflowStep(step_id="s1", name="Slow", tool_name="mock_custom_tool", inputs={"task_id": "t1"})],
        )
        res = ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.FAILED
        assert "timed out" in (res.error or "").lower()

    def test_tool_specific_max_retries_not_overridden_by_global(self):
        calls = [0]

        def always_fail(inputs):
            calls[0] += 1
            raise RuntimeError("persistent error")

        # Tool spec allows only 1 retry, even though executor allows 3
        reg = _make_custom_registry(idempotent=True, max_retries=1, func=always_fail)
        ex = WorkflowExecutor(tool_registry=reg, max_retries=3)
        plan = WorkflowPlan(
            workflow_id="wf-spec-retries",
            steps=[WorkflowStep(step_id="s1", name="Fail", tool_name="mock_custom_tool", inputs={"task_id": "t1"})],
        )
        res = ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.FAILED
        assert calls[0] == 2  # 1 initial + 1 retry (NOT 1 + 3)

    def test_cancellation_during_execution(self):
        token = CancellationToken()

        def slow_tool(inputs):
            time.sleep(0.5)
            return {"status": "success", "simulated": True}

        reg = _make_custom_registry(idempotent=False, timeout_seconds=5.0, func=slow_tool)
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-cancel-exec",
            steps=[WorkflowStep(step_id="s1", name="Slow", tool_name="mock_custom_tool", inputs={"task_id": "t1"})],
        )
        timer = threading.Timer(0.05, token.cancel)
        timer.start()
        try:
            res = ex.execute(plan, cancellation_token=token, granted_scopes=["task:read"])
        finally:
            timer.cancel()
        assert res.final_state == WorkflowState.CANCELLED
        assert "s1" not in res.executed_step_ids

    def test_cancellation_during_retry_waiting(self):
        token = CancellationToken()
        calls = [0]

        def fail_and_cancel_during_wait(inputs):
            calls[0] += 1
            threading.Timer(0.03, token.cancel).start()
            raise RuntimeError("transient")

        reg = _make_custom_registry(idempotent=True, max_retries=3, func=fail_and_cancel_during_wait)
        ex = WorkflowExecutor(tool_registry=reg, retry_delay_seconds=1.0)
        plan = WorkflowPlan(
            workflow_id="wf-cancel-wait",
            steps=[WorkflowStep(step_id="s1", name="Flaky", tool_name="mock_custom_tool", inputs={"task_id": "t1"})],
        )
        start = time.monotonic()
        res = ex.execute(plan, cancellation_token=token, granted_scopes=["task:read"])
        elapsed = time.monotonic() - start
        assert res.final_state == WorkflowState.CANCELLED
        assert calls[0] == 1  # Must not run attempt 2 after cancellation during wait
        assert elapsed < 0.5  # Woke up promptly instead of sleeping full 1.0s

    def test_no_execution_after_cancellation(self):
        token = CancellationToken()
        token.cancel()
        calls = [0]

        def track(inputs):
            calls[0] += 1
            return {"status": "success", "simulated": True}

        reg = _make_custom_registry(func=track)
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-no-exec-cancel",
            steps=[WorkflowStep(step_id="s1", name="Check", tool_name="mock_custom_tool", inputs={"task_id": "t1"})],
        )
        res = ex.execute(plan, cancellation_token=token, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.CANCELLED
        assert calls[0] == 0


# ---------------------------------------------------------------------------
# Phase 4: Plan validation & cycle detection
# ---------------------------------------------------------------------------

class TestPlanValidationAndCycles:
    def test_missing_dependency_rejected(self):
        with pytest.raises(InvalidPlanError, match="unknown dependency 'missing-step'"):
            WorkflowPlan(
                workflow_id="wf-missing-dep",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Step 1",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t1"},
                        dependencies=["missing-step"],
                    )
                ],
            )

    def test_two_step_cycle_reports_cycle_path(self):
        with pytest.raises(InvalidPlanError, match=r"Cyclic dependency.*s1 -> s2 -> s1"):
            WorkflowPlan(
                workflow_id="wf-cycle-2",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Step 1",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t1"},
                        dependencies=["s2"],
                    ),
                    WorkflowStep(
                        step_id="s2",
                        name="Step 2",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t2"},
                        dependencies=["s1"],
                    ),
                ],
            )

    def test_three_step_cycle_reports_cycle_path(self):
        with pytest.raises(InvalidPlanError, match=r"Cyclic dependency.*s1 -> s2 -> s3 -> s1"):
            WorkflowPlan(
                workflow_id="wf-cycle-3",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Step 1",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t1"},
                        dependencies=["s2"],
                    ),
                    WorkflowStep(
                        step_id="s2",
                        name="Step 2",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t2"},
                        dependencies=["s3"],
                    ),
                    WorkflowStep(
                        step_id="s3",
                        name="Step 3",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t3"},
                        dependencies=["s1"],
                    ),
                ],
            )

    def test_self_dependency_rejected(self):
        with pytest.raises(InvalidPlanError, match="cannot depend on itself"):
            WorkflowPlan(
                workflow_id="wf-self-dep",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Self",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t1"},
                        dependencies=["s1"],
                    )
                ],
            )

    def test_valid_dependency_chain_succeeds(self):
        plan = WorkflowPlan(
            workflow_id="wf-valid-chain",
            steps=[
                WorkflowStep(step_id="s1", name="Step 1", tool_name="mock_task_checker", inputs={"task_id": "t1"}),
                WorkflowStep(
                    step_id="s2",
                    name="Step 2",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "t2"},
                    dependencies=["s1"],
                ),
                WorkflowStep(
                    step_id="s3",
                    name="Step 3",
                    tool_name="mock_report_generator",
                    inputs={"title": "Final"},
                    is_consequential=True,
                    dependencies=["s2"],
                ),
            ],
        )
        PlanValidator().validate(plan, granted_scopes=["task:read", "report:write"])

    def test_invalid_dependency_ordering_rejected(self):
        with pytest.raises(InvalidPlanError, match="must appear earlier"):
            WorkflowPlan(
                workflow_id="wf-bad-order",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Step 1",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t1"},
                        dependencies=["s2"],
                    ),
                    WorkflowStep(
                        step_id="s2",
                        name="Step 2",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t2"},
                    ),
                ],
            )


# ---------------------------------------------------------------------------
# Phase 5 & 6: Approval/Audit Hardening & Registry Permissions
# ---------------------------------------------------------------------------

class TestApprovalAuditAndPermissions:
    def test_rejected_plan_zero_tool_invocations_and_audit_event(self):
        calls = [0]

        def spy_report(inputs):
            calls[0] += 1
            return {"status": "success", "simulated": True}

        reg = _make_custom_registry(
            name="mock_report_generator",
            idempotent=False,
            max_retries=0,
            is_consequential=True,
            risk_level=RiskLevel.SENSITIVE,
            required_scopes=["report:write"],
            func=spy_report,
        )
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-rej-zero",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Report",
                    tool_name="mock_report_generator",
                    inputs={"task_id": "secret-arg"},
                    is_consequential=True,
                )
            ],
        )
        sm = WorkflowStateMachine()
        ex.execute(plan, sm, granted_scopes=["report:write"])
        req = ex.get_approval_request_for_step(plan.workflow_id, "s1")
        assert req is not None
        ex.reject_request(req.approval_id, by="Reviewer", comment="Denied")

        res = ex.execute(plan, sm, granted_scopes=["report:write"])
        assert res.final_state == WorkflowState.CANCELLED
        assert calls[0] == 0
        blocked_events = [e for e in res.audit_log if e["event_type"] == "execution_blocked"]
        assert len(blocked_events) == 1
        assert "secret-arg" not in str(blocked_events[0])

    def test_expired_plan_zero_tool_invocations_and_audit_event(self):
        calls = [0]

        def spy_report(inputs):
            calls[0] += 1
            return {"status": "success", "simulated": True}

        reg = _make_custom_registry(
            name="mock_report_generator",
            idempotent=False,
            max_retries=0,
            is_consequential=True,
            risk_level=RiskLevel.SENSITIVE,
            required_scopes=["report:write"],
            func=spy_report,
        )
        ex = WorkflowExecutor(tool_registry=reg, default_approval_ttl_seconds=0)
        plan = WorkflowPlan(
            workflow_id="wf-exp-zero",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Report",
                    tool_name="mock_report_generator",
                    inputs={"task_id": "secret-arg"},
                    is_consequential=True,
                )
            ],
        )
        sm = WorkflowStateMachine()
        ex.execute(plan, sm, granted_scopes=["report:write"])
        time.sleep(0.02)
        res = ex.execute(plan, sm, granted_scopes=["report:write"])
        assert res.final_state == WorkflowState.CANCELLED
        assert calls[0] == 0
        blocked_events = [e for e in res.audit_log if e["event_type"] == "execution_blocked"]
        assert len(blocked_events) == 1
        assert "secret-arg" not in str(blocked_events[0])

    def test_registry_rejects_unknown_unexpected_missing_and_wrong_type_args(self):
        reg = ToolRegistry()
        # Unknown tool
        with pytest.raises(ToolExecutionError):
            reg.execute("nonexistent_tool", {})
        # Missing required arg
        with pytest.raises(InvalidArgumentsError):
            reg.validate_arguments("mock_task_checker", {})
        # Unexpected arg
        with pytest.raises(InvalidArgumentsError):
            reg.validate_arguments("mock_task_checker", {"task_id": "t1", "extra": 123})
        # Incorrect arg type
        with pytest.raises(InvalidArgumentsError):
            reg.validate_arguments("mock_task_checker", {"task_id": 12345})
        # Deny-by-default scopes
        ex = WorkflowExecutor(tool_registry=reg)
        plan = WorkflowPlan(
            workflow_id="wf-scope",
            steps=[WorkflowStep(step_id="s1", name="Check", tool_name="mock_task_checker", inputs={"task_id": "t1"})],
        )
        with pytest.raises(PermissionScopeError):
            ex.execute(plan, granted_scopes=None)
