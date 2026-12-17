"""
Week 2 Policy Tests — Days 8–14

Tests for:
1. Valid workflow plans (pass validation)
2. Missing dependencies
3. Cyclic dependencies
4. Unknown tools
5. Invalid arguments (missing required params)
6. Permission scope violations (risk-level not declared)
7. Approved workflow execution
8. Rejected workflow execution
9. Expired approvals
10. Execution timeouts
11. Bounded retries (idempotent only)
12. Cancellation

All tests use mock mode only. No external actions.
"""

from __future__ import annotations

import time
import pytest

from agentic_workflow.approval_policy import (
    ApprovalExpiredError,
    ApprovalManager,
    ExecutionBlockedError,
)
from agentic_workflow.safe_executor import CancellationToken, SafeExecutor
from agentic_workflow.schemas import (
    ApprovalStatus,
    RiskLevel,
    StepStatus,
    WorkflowPlan,
    WorkflowState,
    WorkflowStep,
    InvalidPlanError,
)
from agentic_workflow.state_machine import WorkflowStateMachine
from agentic_workflow.tools import ToolRegistry, reset_mock_tools_state
from agentic_workflow.validator import (
    PermissionScopeError,
    PlanValidationError,
    PlanValidator,
    ToolArgumentError,
    UnknownToolError,
    validate_plan,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_tools():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


@pytest.fixture
def registry():
    return ToolRegistry()


@pytest.fixture
def approval_manager():
    return ApprovalManager(default_ttl_seconds=300)


@pytest.fixture
def executor(registry, approval_manager):
    return SafeExecutor(
        registry=registry,
        approval_manager=approval_manager,
        step_timeout_seconds=5.0,
        max_retries=2,
        retry_delay_seconds=0.0,
    )


def make_plan(*steps, workflow_id="wf-test-001", description="Test workflow"):
    return WorkflowPlan(
        workflow_id=workflow_id,
        description=description,
        steps=list(steps),
    )


def checker_step(step_id="s1", task_id="task-audit-101", deps=None):
    return WorkflowStep(
        step_id=step_id,
        name=f"Check {step_id}",
        tool_name="mock_task_checker",
        inputs={"task_id": task_id},
        is_consequential=False,
        dependencies=deps or [],
    )


def report_step(step_id="s2", deps=None):
    return WorkflowStep(
        step_id=step_id,
        name=f"Report {step_id}",
        tool_name="mock_report_generator",
        inputs={"title": "Test Report", "sample_data": {"x": 1}},
        is_consequential=True,
        dependencies=deps or [],
    )


# ===========================================================================
# GROUP 1: Plan Validation
# ===========================================================================

class TestPlanValidation:

    # ---- 1. Valid workflow plans ----

    def test_valid_single_step_plan(self, registry):
        plan = make_plan(checker_step())
        # Should not raise
        validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])

    def test_valid_multi_step_plan_with_dependency(self, registry):
        plan = make_plan(
            checker_step("s1"),
            report_step("s2", deps=["s1"]),
        )
        validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])

    def test_valid_plan_no_dependencies(self, registry):
        plan = make_plan(
            checker_step("s1"),
            checker_step("s2", task_id="task-sync-202"),
        )
        validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])

    # ---- 2. Missing dependencies ----

    def test_missing_dependency_raises_plan_validation_error(self, registry):
        # WorkflowPlan.__init__ raises InvalidPlanError (which is a PlanValidationError parent)
        # on unknown dependencies before even reaching validate_plan.
        with pytest.raises((PlanValidationError, InvalidPlanError), match="ghost-step"):
            WorkflowPlan(
                workflow_id="wf-bad",
                description="Bad plan",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Bad step",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "task-audit-101"},
                        dependencies=["ghost-step"],
                    )
                ],
            )

    def test_dependency_not_appearing_before_step_raises_error(self):
        """Dependencies must appear earlier in the step list."""
        with pytest.raises(InvalidPlanError):
            WorkflowPlan(
                workflow_id="wf-order",
                description="Forward dep",
                steps=[
                    WorkflowStep(
                        step_id="s1",
                        name="Step 1",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t1"},
                        dependencies=["s2"],  # s2 not yet seen
                    ),
                    WorkflowStep(
                        step_id="s2",
                        name="Step 2",
                        tool_name="mock_task_checker",
                        inputs={"task_id": "t2"},
                    ),
                ],
            )

    # ---- 3. Cyclic dependencies ----

    def test_cyclic_dependency_detected(self, registry):
        """Cycle: s1 -> s2 -> s1 is impossible with forward-only deps,
        but a validator DFS still catches runtime-inserted cycles."""
        validator = PlanValidator(registry)
        # Build a plan that passes schema (forward-only), then manually inject cycle
        plan = make_plan(
            checker_step("s1"),
            checker_step("s2", deps=["s1"]),
        )
        # Manually inject a backward dep to simulate cycle for DFS test
        plan.steps[0].dependencies = ["s2"]
        cycle_error = validator._detect_cycles(
            [s.step_id for s in plan.steps],
            {s.step_id: s for s in plan.steps},
        )
        assert cycle_error is not None
        assert "Cyclic" in cycle_error

    def test_self_dependency_raises_error(self):
        with pytest.raises(InvalidPlanError, match="cannot depend on itself"):
            WorkflowPlan(
                workflow_id="wf-self",
                description="Self dep",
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

    # ---- 4. Unknown tools ----

    def test_unknown_tool_raises_unknown_tool_error(self, registry):
        plan = WorkflowPlan(
            workflow_id="wf-unknown",
            description="Unknown tool",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Dangerous",
                    tool_name="rm_rf_slash",
                    inputs={},
                )
            ],
        )
        with pytest.raises(UnknownToolError, match="rm_rf_slash"):
            validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])

    def test_registry_rejects_unregistered_tool_at_execute(self, registry):
        from agentic_workflow.tools import ToolExecutionError
        with pytest.raises(ToolExecutionError, match="Security violation"):
            registry.execute("curl_external_api", {})

    # ---- 5. Invalid arguments (missing required params) ----

    def test_missing_required_argument_raises_tool_argument_error(self, registry):
        """mock_task_checker requires 'task_id'."""
        plan = WorkflowPlan(
            workflow_id="wf-noarg",
            description="Missing task_id",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="No arg",
                    tool_name="mock_task_checker",
                    inputs={},   # missing task_id
                )
            ],
        )
        with pytest.raises(ToolArgumentError, match="task_id"):
            validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])

    def test_valid_arguments_pass_validation(self, registry):
        plan = make_plan(checker_step("s1", task_id="task-audit-101"))
        validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])  # no exception

    # ---- 6. Permission scope violations ----

    def test_permission_scope_violation_consequential_undeclared(self, registry):
        """mock_report_generator is SENSITIVE. Step must have is_consequential=True."""
        plan = WorkflowPlan(
            workflow_id="wf-scope",
            description="Scope violation",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Report without flag",
                    tool_name="mock_report_generator",
                    inputs={"title": "Undeclared report"},
                    is_consequential=False,   # <-- violation: tool is SENSITIVE but flag is False
                )
            ],
        )
        with pytest.raises(PermissionScopeError, match="is_consequential"):
            validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])

    def test_permission_scope_passes_with_correct_flag(self, registry):
        plan = make_plan(report_step("s1"))
        validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])   # no exception


# ===========================================================================
# GROUP 2: Approval Lifecycle
# ===========================================================================

class TestApprovalLifecycle:

    # ---- 7. Approved workflow execution ----

    def test_approved_workflow_executes_successfully(self, executor):
        plan = make_plan(
            checker_step("s1"),
            report_step("s2", deps=["s1"]),
        )
        sm = WorkflowStateMachine()

        # First execute — will stop at s2 awaiting approval
        result1 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result1.final_state == WorkflowState.AWAITING_APPROVAL

        # Find the pending approval
        req = None
        for r in executor.approval_manager.get_all_requests().values():
            if r.step_id == "s2":
                req = r
                break
        assert req is not None
        assert req.status == ApprovalStatus.PENDING

        # Grant approval
        executor.approval_manager.approve(req.approval_id, by="Suhani A", comment="LGTM")

        # Resume — should complete
        result2 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result2.final_state == WorkflowState.SUCCEEDED
        assert "s1" in result2.executed_step_ids
        assert "s2" in result2.executed_step_ids

    # ---- 8. Rejected workflow execution ----

    def test_rejected_approval_cancels_workflow_no_tool_runs(self, executor):
        from agentic_workflow.tools import _MOCK_GENERATED_REPORTS

        plan = make_plan(
            checker_step("s1"),
            report_step("s2", deps=["s1"]),
        )
        sm = WorkflowStateMachine()

        # Execute to get to awaiting_approval
        result1 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result1.final_state == WorkflowState.AWAITING_APPROVAL

        # Reject
        req = next(
            r for r in executor.approval_manager.get_all_requests().values()
            if r.step_id == "s2"
        )
        executor.approval_manager.reject(req.approval_id, by="Suhani A", comment="Not approved.")

        # Resume — should cancel, NOT execute report generator
        result2 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result2.final_state == WorkflowState.CANCELLED
        assert "s2" not in result2.executed_step_ids

        # Verify report generator was NEVER called
        assert len(_MOCK_GENERATED_REPORTS) == 0, (
            "mock_report_generator must NEVER execute after rejection"
        )

    # ---- 9. Expired approvals ----

    def test_expired_approval_blocks_execution(self):
        """Create an approval with 0s TTL, then verify it expires immediately."""
        manager = ApprovalManager(default_ttl_seconds=0)
        req = manager.create_request(
            workflow_id="wf-exp",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Test expiry",
            ttl_seconds=0,
        )
        # Tiny sleep to ensure at least 1ms passes
        time.sleep(0.01)
        assert manager.is_expired(req.approval_id)

        with pytest.raises(ApprovalExpiredError, match="expired"):
            manager.approve(req.approval_id, by="Suhani A")

    def test_expired_approval_in_executor_fails_workflow(self):
        manager = ApprovalManager(default_ttl_seconds=300)
        registry = ToolRegistry()
        ex = SafeExecutor(registry=registry, approval_manager=manager, step_timeout_seconds=5.0)

        plan = make_plan(report_step("s1"))
        sm = WorkflowStateMachine()

        # First run — creates approval request and blocks
        result1 = ex.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result1.final_state == WorkflowState.AWAITING_APPROVAL

        # Manually approve
        req = next(iter(manager.get_all_requests().values()))
        manager.approve(req.approval_id, by="Suhani A")

        # Now tamper: force-expire by backdating the creation time
        from datetime import timedelta
        manager._created_at_map[req.approval_id] = (
            manager._created_at_map[req.approval_id] - timedelta(seconds=400)
        )

        # Resume — should end in CANCELLED (consistent with WorkflowExecutor)
        result2 = ex.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result2.final_state == WorkflowState.CANCELLED
        assert "expired" in (result2.error or "").lower()

    def test_assert_executable_raises_on_expired(self):
        manager = ApprovalManager(default_ttl_seconds=0)
        req = manager.create_request(
            workflow_id="wf-x",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Test",
            ttl_seconds=0,
        )
        time.sleep(0.01)
        with pytest.raises(ApprovalExpiredError):
            manager.assert_executable(req.approval_id)

    def test_assert_executable_raises_on_rejection(self):
        manager = ApprovalManager()
        req = manager.create_request(
            workflow_id="wf-x",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Test",
        )
        manager.reject(req.approval_id, by="Suhani A")
        with pytest.raises(ExecutionBlockedError, match="rejected"):
            manager.assert_executable(req.approval_id)

    def test_assert_executable_raises_on_pending(self):
        manager = ApprovalManager()
        req = manager.create_request(
            workflow_id="wf-x",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Test",
        )
        with pytest.raises(ExecutionBlockedError, match="pending"):
            manager.assert_executable(req.approval_id)

    def test_assert_executable_raises_on_consumed(self):
        manager = ApprovalManager()
        req = manager.create_request(
            workflow_id="wf-x",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Test",
        )
        manager.approve(req.approval_id)
        manager.consume(req.approval_id)
        with pytest.raises(ExecutionBlockedError, match="consumed"):
            manager.assert_executable(req.approval_id)

    def test_audit_log_records_all_events(self):
        manager = ApprovalManager()
        req = manager.create_request(
            workflow_id="wf-audit",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Audit test",
        )
        manager.approve(req.approval_id, by="Suhani A", comment="OK")
        manager.consume(req.approval_id)

        log = manager.get_audit_log()
        event_types = [e.event_type for e in log]
        assert "created" in event_types
        assert "approved" in event_types
        assert "consumed" in event_types

    def test_audit_log_records_rejection(self):
        manager = ApprovalManager()
        req = manager.create_request(
            workflow_id="wf-audit-rej",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Rejection test",
        )
        manager.reject(req.approval_id, by="Suhani A", comment="Denied")

        log = manager.get_audit_log()
        event_types = [e.event_type for e in log]
        assert "rejected" in event_types

    def test_audit_log_records_expiry_on_approve_attempt(self):
        manager = ApprovalManager(default_ttl_seconds=0)
        req = manager.create_request(
            workflow_id="wf-exp-log",
            step_id="s1",
            tool_name="mock_report_generator",
            inputs={"title": "X"},
            reason="Expiry audit test",
            ttl_seconds=0,
        )
        time.sleep(0.01)
        with pytest.raises(ApprovalExpiredError):
            manager.approve(req.approval_id)

        log = manager.get_audit_log()
        event_types = [e.event_type for e in log]
        assert "expired" in event_types


# ===========================================================================
# GROUP 3: Safe Executor — Timeouts, Retries, Cancellation
# ===========================================================================

class TestSafeExecutorPolicies:

    # ---- 10. Execution timeouts ----

    def test_step_timeout_fails_workflow(self, registry, approval_manager):
        """Set a very tight timeout; the tool should 'exceed' it in mock simulation."""

        # Patch the registry to use a slow tool
        import unittest.mock as mock

        slow_checker = mock.MagicMock(side_effect=lambda inputs: (
            time.sleep(0.2) or {"status": "success", "task_id": "x", "simulated": True}
        ))

        ex = SafeExecutor(
            registry=registry,
            approval_manager=approval_manager,
            step_timeout_seconds=0.05,   # 50ms — slow tool will exceed this
            max_retries=0,
            retry_delay_seconds=0.0,
        )
        # Monkey-patch the registry execute to use slow tool
        original_execute = ex.registry.execute
        def slow_execute(name, inputs):
            if name == "mock_task_checker":
                time.sleep(0.2)
                return {"status": "success", "task_id": inputs.get("task_id"), "simulated": True}
            return original_execute(name, inputs)

        ex.registry.execute = slow_execute  # type: ignore

        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()
        result = ex.execute(plan, sm, granted_scopes=["task:read", "report:write"])

        assert result.final_state == WorkflowState.FAILED
        assert "timed out" in (result.error or "").lower()

    # ---- 11. Bounded retries (idempotent only) ----

    def test_idempotent_tool_retried_on_transient_failure(self, registry, approval_manager):
        """Idempotent (non-consequential) tools are retried up to max_retries times."""
        call_count = [0]

        def flaky_checker(inputs):
            call_count[0] += 1
            if call_count[0] < 3:
                raise Exception("Transient failure")
            return {"status": "success", "task_id": inputs["task_id"], "simulated": True}

        ex = SafeExecutor(
            registry=registry,
            approval_manager=approval_manager,
            step_timeout_seconds=5.0,
            max_retries=3,
            retry_delay_seconds=0.0,
        )
        ex.registry._tools["mock_task_checker"] = flaky_checker

        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()
        result = ex.execute(plan, sm, granted_scopes=["task:read", "report:write"])

        assert result.final_state == WorkflowState.SUCCEEDED
        assert call_count[0] == 3   # Failed twice, succeeded on 3rd

    def test_idempotent_tool_fails_after_max_retries_exhausted(self, registry, approval_manager):
        """After max_retries exhausted, workflow fails."""
        def always_fails(inputs):
            raise Exception("Always fails")

        ex = SafeExecutor(
            registry=registry,
            approval_manager=approval_manager,
            step_timeout_seconds=5.0,
            max_retries=2,
            retry_delay_seconds=0.0,
        )
        ex.registry._tools["mock_task_checker"] = always_fails

        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()
        result = ex.execute(plan, sm, granted_scopes=["task:read", "report:write"])

        assert result.final_state == WorkflowState.FAILED
        record = ex.get_execution_records().get("s1")
        assert record is not None
        assert record["attempts"] == 3  # 1 original + 2 retries

    def test_non_idempotent_tool_not_retried(self, registry, approval_manager):
        """Consequential (non-idempotent) tools are NEVER retried."""
        call_count = [0]

        def failing_report(inputs):
            call_count[0] += 1
            raise Exception("Report generation failed")

        ex = SafeExecutor(
            registry=registry,
            approval_manager=approval_manager,
            step_timeout_seconds=5.0,
            max_retries=5,
            retry_delay_seconds=0.0,
        )
        ex.registry._tools["mock_report_generator"] = failing_report

        plan = make_plan(report_step("s1"))
        sm = WorkflowStateMachine()

        # First run: awaiting approval
        result1 = ex.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result1.final_state == WorkflowState.AWAITING_APPROVAL

        # Approve
        req = next(iter(ex.approval_manager.get_all_requests().values()))
        ex.approval_manager.approve(req.approval_id, by="Suhani A")

        # Resume: should fail without retrying
        result2 = ex.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result2.final_state == WorkflowState.FAILED
        assert call_count[0] == 1, "Non-idempotent tool must NEVER be retried"

    # ---- 12. Cancellation ----

    def test_cancellation_before_step_stops_workflow(self, executor):
        token = CancellationToken()
        token.cancel()  # Cancel before execution starts

        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()
        result = executor.execute(plan, sm, cancellation_token=token, granted_scopes=["task:read", "report:write"])

        assert result.final_state == WorkflowState.CANCELLED
        assert "s1" not in result.executed_step_ids

    def test_cancellation_between_steps(self, registry, approval_manager):
        """Cancellation token cancelled after first step, before second."""
        token = CancellationToken()
        call_count = [0]

        def cancelling_checker(inputs):
            call_count[0] += 1
            if call_count[0] >= 1:
                token.cancel()   # Cancel after first tool call
            return {"status": "success", "task_id": inputs["task_id"], "simulated": True}

        ex = SafeExecutor(
            registry=registry,
            approval_manager=approval_manager,
            step_timeout_seconds=5.0,
            max_retries=0,
        )
        ex.registry._tools["mock_task_checker"] = cancelling_checker

        plan = make_plan(
            checker_step("s1"),
            checker_step("s2", task_id="task-sync-202"),
        )
        sm = WorkflowStateMachine()
        result = ex.execute(plan, sm, cancellation_token=token, granted_scopes=["task:read", "report:write"])

        assert result.final_state == WorkflowState.CANCELLED
        assert "s1" in result.executed_step_ids
        assert "s2" not in result.executed_step_ids

    def test_reset_clears_all_state(self, executor):
        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()
        executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])

        executor.reset()
        assert len(executor.get_execution_records()) == 0
        assert len(executor.approval_manager.get_all_requests()) == 0


# ===========================================================================
# GROUP 4: Integration
# ===========================================================================

class TestWeek2Integration:

    def test_full_approved_workflow_two_steps(self, executor):
        """Full end-to-end: check task then generate approved report."""
        plan = make_plan(
            checker_step("s1", task_id="task-audit-101"),
            report_step("s2", deps=["s1"]),
        )
        sm = WorkflowStateMachine()

        # Phase 1: Runs s1, blocks at s2
        r1 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert r1.final_state == WorkflowState.AWAITING_APPROVAL
        assert "s1" in r1.executed_step_ids
        assert "s2" not in r1.executed_step_ids

        # Approve
        req = next(
            r for r in executor.approval_manager.get_all_requests().values()
            if r.step_id == "s2"
        )
        executor.approval_manager.approve(req.approval_id, by="Suhani A", comment="Approved for demo")

        # Phase 2: Resume and complete
        r2 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert r2.final_state == WorkflowState.SUCCEEDED
        assert "s1" in r2.executed_step_ids
        assert "s2" in r2.executed_step_ids
        assert r2.step_outputs["s2"]["status"] == "success"

    def test_full_rejected_workflow_no_tool_runs(self, executor):
        """Full end-to-end: rejection guarantees report generator never runs."""
        from agentic_workflow.tools import _MOCK_GENERATED_REPORTS

        plan = make_plan(
            checker_step("s1"),
            report_step("s2", deps=["s1"]),
        )
        sm = WorkflowStateMachine()

        r1 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert r1.final_state == WorkflowState.AWAITING_APPROVAL

        req = next(
            r for r in executor.approval_manager.get_all_requests().values()
            if r.step_id == "s2"
        )
        executor.approval_manager.reject(req.approval_id, by="Suhani A", comment="Denied for demo")

        r2 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert r2.final_state == WorkflowState.CANCELLED
        assert "s2" not in r2.executed_step_ids
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_plan_with_invalid_tool_fails_immediately(self, executor):
        plan = WorkflowPlan(
            workflow_id="wf-bad-tool",
            description="Bad tool",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Hack",
                    tool_name="system_shell_exec",
                    inputs={},
                )
            ],
        )
        sm = WorkflowStateMachine()
        result = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result.final_state == WorkflowState.FAILED
        assert "system_shell_exec" in (result.error or "") or "unknown" in (result.error or "").lower()

    def test_workflow_executor_validate_plan_scope_enforcement(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry)
        plan = make_plan(checker_step("s1"))
        # mock_task_checker requires scope 'task:read'
        with pytest.raises(PermissionScopeError, match="task:read"):
            wf_exec.validate_plan(plan, granted_scopes=["wrong:scope"])

        # Granted valid scope passes
        wf_exec.validate_plan(plan, granted_scopes=["task:read"])

    def test_workflow_executor_cancel_explicit_call(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry)
        plan = make_plan(report_step("s1"))
        sm = WorkflowStateMachine()

        # Phase 1: stops at awaiting approval
        r1 = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert r1.final_state == WorkflowState.AWAITING_APPROVAL

        # Explicit cancel
        r2 = wf_exec.cancel(plan, sm, reason="User cancelled plan")
        assert r2.final_state == WorkflowState.CANCELLED
        assert plan.state == WorkflowState.CANCELLED

        # Verify pending approval request is invalidated
        req = wf_exec.get_approval_request_for_step(plan.workflow_id, "s1")
        assert req is not None
        assert req.status == ApprovalStatus.REJECTED

    def test_workflow_executor_approval_expiry_rejection(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        # TTL of 0 seconds so request expires immediately
        wf_exec = WorkflowExecutor(tool_registry=registry, default_approval_ttl_seconds=0)
        plan = make_plan(report_step("s1"))
        sm = WorkflowStateMachine()

        r1 = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert r1.final_state == WorkflowState.AWAITING_APPROVAL

        req = wf_exec.get_approval_request_for_step(plan.workflow_id, "s1")
        assert req is not None
        time.sleep(0.01)

        with pytest.raises(ApprovalExpiredError):
            wf_exec.approve_request(req.approval_id, by="Suhani A")

    def test_workflow_executor_audit_log_captured(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry)
        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()

        result = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result.final_state == WorkflowState.SUCCEEDED
        assert len(result.audit_log) > 0
        event_types = [a["event_type"] for a in result.audit_log]
        assert "step_started" in event_types
        assert "step_completed" in event_types
        # Verify no raw inputs leak into audit log
        for event in result.audit_log:
            assert "inputs" not in event
            assert "task-audit-101" not in str(event.get("outcome", ""))

    def test_repeated_approval_action_rejected(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry)
        plan = make_plan(report_step("s1"))
        sm = WorkflowStateMachine()

        wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        req = wf_exec.get_approval_request_for_step(plan.workflow_id, "s1")
        assert req is not None

        wf_exec.approve_request(req.approval_id, by="Suhani A")
        with pytest.raises(ValueError, match="already been resolved"):
            wf_exec.approve_request(req.approval_id, by="Suhani A")

    def test_repeated_rejection_action_rejected(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry)
        plan = make_plan(report_step("s1"))
        sm = WorkflowStateMachine()

        wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        req = wf_exec.get_approval_request_for_step(plan.workflow_id, "s1")
        assert req is not None

        wf_exec.reject_request(req.approval_id, by="Suhani A")
        with pytest.raises(ValueError, match="already been resolved"):
            wf_exec.reject_request(req.approval_id, by="Suhani A")

    def test_invalid_approval_request_id_raises_key_error(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry)
        with pytest.raises(KeyError, match="not found"):
            wf_exec.approve_request("non-existent-id")
        with pytest.raises(KeyError, match="not found"):
            wf_exec.reject_request("non-existent-id")

    def test_execution_after_expiry_cancels_and_blocks_tool(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        from agentic_workflow.tools import _MOCK_GENERATED_REPORTS
        wf_exec = WorkflowExecutor(tool_registry=registry, default_approval_ttl_seconds=300)
        plan = make_plan(report_step("s1"))
        sm = WorkflowStateMachine()

        wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        req = wf_exec.get_approval_request_for_step(plan.workflow_id, "s1")
        assert req is not None

        # Expire request manually
        req.expire()

        # Resuming execution must halt and cancel
        res = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert res.final_state == WorkflowState.CANCELLED
        assert "s1" not in res.executed_step_ids
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_normal_execution_within_timeout(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry, step_timeout_seconds=5.0)
        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()
        result = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result.final_state == WorkflowState.SUCCEEDED
        assert "s1" in result.executed_step_ids
        assert result.error is None

    def test_timeout_error_recorded_in_workflow_result(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry, step_timeout_seconds=0.01)

        # Monkey-patch mock_task_checker to simulate slow response
        orig = wf_exec.tool_registry._tools["mock_task_checker"]
        try:
            wf_exec.tool_registry._tools["mock_task_checker"] = lambda inputs: (
                time.sleep(0.1) or {"status": "success", "simulated": True}
            )
            plan = make_plan(checker_step("s1"))
            sm = WorkflowStateMachine()
            result = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
            assert result.final_state == WorkflowState.FAILED
            assert "timed out" in (result.error or "").lower()
            assert any(a["event_type"] == "step_timeout" for a in result.audit_log)
        finally:
            wf_exec.tool_registry._tools["mock_task_checker"] = orig

    def test_successful_first_attempt_retries(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry, max_retries=3)
        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()
        result = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
        assert result.final_state == WorkflowState.SUCCEEDED
        # No retry events should have fired
        assert not any(a["event_type"] == "step_retry" for a in result.audit_log)

    def test_successful_retry_on_second_attempt(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry, max_retries=3, retry_delay_seconds=0.0)
        call_count = [0]

        def flaky_tool(inputs):
            call_count[0] += 1
            if call_count[0] == 1:
                raise Exception("Transient network blip")
            return {"status": "success", "task_id": inputs.get("task_id"), "simulated": True}

        orig = wf_exec.tool_registry._tools["mock_task_checker"]
        try:
            wf_exec.tool_registry._tools["mock_task_checker"] = flaky_tool
            plan = make_plan(checker_step("s1"))
            sm = WorkflowStateMachine()
            result = wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
            assert result.final_state == WorkflowState.SUCCEEDED
            assert call_count[0] == 2
            assert any(a["event_type"] == "step_retry" for a in result.audit_log)
        finally:
            wf_exec.tool_registry._tools["mock_task_checker"] = orig

    def test_no_retry_after_cancellation(self, registry):
        from agentic_workflow.executor import WorkflowExecutor, CancellationToken
        token = CancellationToken()
        token.cancel()

        call_count = [0]
        def counting_tool(inputs):
            call_count[0] += 1
            return {"status": "success", "simulated": True}

        wf_exec = WorkflowExecutor(tool_registry=registry, max_retries=3)
        orig = wf_exec.tool_registry._tools["mock_task_checker"]
        try:
            wf_exec.tool_registry._tools["mock_task_checker"] = counting_tool
            plan = make_plan(checker_step("s1"))
            sm = WorkflowStateMachine()
            result = wf_exec.execute(plan, sm, cancellation_token=token, granted_scopes=["task:read", "report:write"])
            assert result.final_state == WorkflowState.CANCELLED
            assert call_count[0] == 0
        finally:
            wf_exec.tool_registry._tools["mock_task_checker"] = orig

    def test_cancel_pending_workflow_in_draft(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        wf_exec = WorkflowExecutor(tool_registry=registry)
        plan = make_plan(checker_step("s1"), report_step("s2", deps=["s1"]))
        sm = WorkflowStateMachine()

        # Cancel before starting
        result = wf_exec.cancel(plan, sm, reason="Cancelled in draft")
        assert result.final_state == WorkflowState.CANCELLED
        assert plan.state == WorkflowState.CANCELLED
        assert all(s.status == StepStatus.CANCELLED for s in plan.steps)

    def test_cancelled_workflow_cannot_restart(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        from agentic_workflow.state_machine import InvalidStateTransitionError
        wf_exec = WorkflowExecutor(tool_registry=registry)
        plan = make_plan(checker_step("s1"))
        sm = WorkflowStateMachine()

        wf_exec.cancel(plan, sm)
        assert sm.current_state == WorkflowState.CANCELLED

        with pytest.raises(InvalidStateTransitionError, match="terminal state"):
            wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])

    def test_tool_restrictions_cannot_be_bypassed_via_input_parameters(self, registry):
        from agentic_workflow.executor import WorkflowExecutor
        from agentic_workflow.schemas import ToolArgumentError
        wf_exec = WorkflowExecutor(tool_registry=registry)

        # Attempt to inject unknown tool or shell command via inputs -> rejected upfront
        plan = make_plan(WorkflowStep(
            step_id="s1",
            name="Injection Attempt",
            tool_name="mock_task_checker",
            inputs={"task_id": "audit-1", "override_tool": "system_exec", "command": "rm -rf /"},
            is_consequential=False,
        ))
        sm = WorkflowStateMachine()
        with pytest.raises(ToolArgumentError, match="unexpected argument"):
            wf_exec.execute(plan, sm, granted_scopes=["task:read", "report:write"])
