"""
Week 2 Demonstration Script — Day 14

Demonstrates:
1. APPROVED workflow: plan validates, runs, approval granted, report generated.
2. REJECTED workflow: plan validates, runs, approval denied, report NEVER generated.

No external actions. All mock mode.
"""

from __future__ import annotations

import sys
import textwrap
from datetime import datetime, timezone

from agentic_workflow.approval_policy import ApprovalManager
from agentic_workflow.executor import WorkflowExecutor
from agentic_workflow.schemas import WorkflowPlan, WorkflowState, WorkflowStep
from agentic_workflow.state_machine import WorkflowStateMachine
from agentic_workflow.tools import ToolRegistry, _MOCK_GENERATED_REPORTS, reset_mock_tools_state
from agentic_workflow.validator import validate_plan


SEP = "=" * 70
SUB = "-" * 50


def banner(title: str) -> None:
    print(f"\n{SEP}")
    print(f"  {title}")
    print(f"{SEP}")


def section(title: str) -> None:
    print(f"\n{SUB}")
    print(f"  {title}")
    print(SUB)


def report_result(result, label: str = "Result") -> None:
    print(f"\n  {label}:")
    print(f"    state          : {result.final_state.value}")
    print(f"    executed steps : {result.executed_step_ids}")
    print(f"    summary        : {result.summary}")
    if result.error:
        print(f"    error          : {result.error}")


def make_two_step_plan(workflow_id: str) -> WorkflowPlan:
    return WorkflowPlan(
        workflow_id=workflow_id,
        description="Check task status, then generate a summary report.",
        steps=[
            WorkflowStep(
                step_id="step-check",
                name="Check Task Status",
                tool_name="mock_task_checker",
                inputs={"task_id": "task-audit-101"},
                is_consequential=False,
            ),
            WorkflowStep(
                step_id="step-report",
                name="Generate Summary Report",
                tool_name="mock_report_generator",
                inputs={"title": "Week 2 Demo Report", "sample_data": {"source": "task-audit-101"}},
                is_consequential=True,
                dependencies=["step-check"],
            ),
        ],
    )


# ===========================================================================
# DEMO 1: APPROVED WORKFLOW
# ===========================================================================

def demo_approved_workflow() -> None:
    banner("DEMO 1: APPROVED WORKFLOW")
    reset_mock_tools_state()

    registry = ToolRegistry()
    approval_manager = ApprovalManager(default_ttl_seconds=300)
    executor = WorkflowExecutor(tool_registry=registry, approval_manager=approval_manager)
    sm = WorkflowStateMachine()

    plan = make_two_step_plan("wf-demo-approved")

    # ---- Step A: Validate plan ----
    section("Step A: Plan Validation")
    validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])
    print("  ✓ Plan validated successfully.")
    print(f"    workflow_id : {plan.workflow_id}")
    print(f"    run_id      : {plan.run_id}")
    print(f"    steps       : {[s.step_id for s in plan.steps]}")

    # ---- Step B: Phase 1 Execution ----
    section("Step B: Phase 1 Execution")
    result1 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
    report_result(result1, "Phase 1 result")
    assert result1.final_state == WorkflowState.AWAITING_APPROVAL, (
        f"Expected AWAITING_APPROVAL, got {result1.final_state.value}"
    )
    print("\n  ➜ Workflow blocked at step-report awaiting explicit approval.")

    # ---- Step C: Approval ----
    section("Step C: Approval Decision")
    req = next(
        r for r in approval_manager.get_all_requests().values()
        if r.step_id == "step-report"
    )
    print(f"  Approval request id : {req.approval_id}")
    print(f"  Tool                : {req.tool_name}")
    print(f"  Risk level          : {req.risk_level.value}")
    print(f"  Reason              : {req.reason}")

    approval_manager.approve(
        req.approval_id,
        by="Suhani A (SDE 3)",
        comment="Reviewed inputs. Approving report generation.",
    )
    print(f"\n  ✓ Approval GRANTED by: {req.decided_by}")
    print(f"    Comment: {req.decision_details}")

    # ---- Step D: Phase 2 Execution ----
    section("Step D: Phase 2 Execution (Resume after approval)")
    result2 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
    report_result(result2, "Phase 2 result")
    assert result2.final_state == WorkflowState.SUCCEEDED
    assert "step-report" in result2.executed_step_ids

    print(f"\n  Report output: {result2.step_outputs.get('step-report')}")

    # ---- Step E: Verify report was generated ----
    section("Step E: Mock Report Storage Verification")
    print(f"  Reports generated: {len(_MOCK_GENERATED_REPORTS)}")
    for rid, rep in _MOCK_GENERATED_REPORTS.items():
        print(f"    [{rid}] title={rep['title']!r}, simulated={rep['simulated']}")

    # ---- Step F: Audit log ----
    section("Step F: Approval Audit Log")
    for event in approval_manager.get_audit_log():
        print(f"  [{event.timestamp}] {event.event_type.upper():10} "
              f"approval={event.approval_id} step={event.step_id} actor={event.actor}")

    print(f"\n  ✅ DEMO 1 PASSED — Approved workflow executed successfully.\n")


# ===========================================================================
# DEMO 2: REJECTED WORKFLOW
# ===========================================================================

def demo_rejected_workflow() -> None:
    banner("DEMO 2: REJECTED WORKFLOW — TOOL MUST NEVER EXECUTE")
    reset_mock_tools_state()

    registry = ToolRegistry()
    approval_manager = ApprovalManager(default_ttl_seconds=300)
    executor = WorkflowExecutor(tool_registry=registry, approval_manager=approval_manager)
    sm = WorkflowStateMachine()

    plan = make_two_step_plan("wf-demo-rejected")

    # ---- Step A: Validate plan ----
    section("Step A: Plan Validation")
    validate_plan(plan, registry, granted_scopes=["task:read", "report:write"])
    print("  ✓ Plan validated successfully.")

    # ---- Step B: Phase 1 Execution ----
    section("Step B: Phase 1 Execution")
    result1 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
    report_result(result1, "Phase 1 result")
    assert result1.final_state == WorkflowState.AWAITING_APPROVAL

    # ---- Step C: Rejection ----
    section("Step C: Rejection Decision")
    req = next(
        r for r in approval_manager.get_all_requests().values()
        if r.step_id == "step-report"
    )
    print(f"  Approval request id : {req.approval_id}")
    print(f"  Tool                : {req.tool_name}")

    approval_manager.reject(
        req.approval_id,
        by="Suhani A (SDE 3)",
        comment="Risk review failed. Rejecting report generation.",
    )
    print(f"\n  ✗ Approval REJECTED by: {req.decided_by}")
    print(f"    Comment: {req.decision_details}")

    # ---- Step D: Resume after rejection ----
    section("Step D: Resume after Rejection")
    result2 = executor.execute(plan, sm, granted_scopes=["task:read", "report:write"])
    report_result(result2, "Phase 2 result")
    assert result2.final_state == WorkflowState.CANCELLED
    assert "step-report" not in result2.executed_step_ids

    # ---- Step E: Verify report was NEVER generated ----
    section("Step E: Safety Verification — Report Must Not Exist")
    print(f"  Reports generated: {len(_MOCK_GENERATED_REPORTS)}")
    if len(_MOCK_GENERATED_REPORTS) == 0:
        print("  ✓ SAFETY VERIFIED: mock_report_generator was NEVER called after rejection.")
    else:
        print("  ✗ SAFETY VIOLATION: report generator was called despite rejection!")
        sys.exit(1)

    # ---- Step F: Audit log ----
    section("Step F: Approval Audit Log")
    for event in approval_manager.get_audit_log():
        print(f"  [{event.timestamp}] {event.event_type.upper():10} "
              f"approval={event.approval_id} step={event.step_id} actor={event.actor}")

    print(f"\n  ✅ DEMO 2 PASSED — Rejected workflow: tool never executed.\n")


# ===========================================================================
# MAIN
# ===========================================================================

if __name__ == "__main__":
    print(f"\nWeek 2 Demonstration — W4 Agentic Workflow Engine")
    print(f"Suhani A | SDE 3 | {datetime.now(timezone.utc).isoformat()}")

    demo_approved_workflow()
    demo_rejected_workflow()

    banner("ALL DEMOS PASSED")
    print("  Approved workflow  → SUCCEEDED, report generated ✓")
    print("  Rejected workflow  → CANCELLED, tool never ran ✓")
    print()
