"""
Week 4 Final End-to-End Release Demo (Day 30).

Demonstrates:
  Scenario A: Successful multi-step workflow (validation, progress, audit, completion)
  Scenario B: Approval-required workflow (pending block -> approve -> execute -> succeeded)
  Scenario C: Failure scenarios (rejected approval + cyclic workflow plan, 0 prohibited calls)
  Scenario D: Deterministic replay (replaying versioned fixture twice with identical results)

Uses only harmless mock tools and isolated temporary directories so local runtime data
under data/ is preserved untouched. Returns a nonzero exit code if any scenario fails.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile

from agentic_workflow import (
    CheckpointStore,
    ExecutionBlockedError,
    InvalidPlanError,
    PlanValidator,
    ProgressEmitter,
    ProposalService,
    ProposalStatus,
    ProposalStore,
    ToolRegistry,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStep,
    enforce_registry_policies,
    reset_mock_tools_state,
)
from agentic_workflow.replay import load_replay_fixture, run_replay_fixture
from agentic_workflow.tools import _MOCK_GENERATED_REPORTS


def scenario_a_successful_workflow(tmp_dir: Path) -> None:
    print("=" * 72)
    print("  SCENARIO A: SUCCESSFUL MULTI-STEP WORKFLOW")
    print("=" * 72)
    reset_mock_tools_state()

    registry = ToolRegistry()
    enforce_registry_policies(registry)
    emitter = ProgressEmitter()
    executor = WorkflowExecutor(
        tool_registry=registry,
        checkpoint_store=CheckpointStore(tmp_dir / "scen_a_ckpts"),
        progress_emitter=emitter,
    )

    plan = WorkflowPlan(
        workflow_id="wf-w4-demo-a",
        description="Two-step informational audit check",
        steps=[
            WorkflowStep(
                step_id="step-1",
                name="Check Primary Task",
                tool_name="mock_task_checker",
                inputs={"task_id": "task-audit-101"},
            ),
            WorkflowStep(
                step_id="step-2",
                name="Check Secondary Task",
                tool_name="mock_task_checker",
                inputs={"task_id": "task-sync-202"},
                dependencies=["step-1"],
            ),
        ],
    )
    PlanValidator(registry).validate(plan, granted_scopes=["task:read"])
    result = executor.execute(plan, granted_scopes=["task:read"])
    events = emitter.get_events(plan.workflow_id)
    audits = [a for a in executor.audit_events if a.get("workflow_id") == plan.workflow_id]

    assert result.final_state == WorkflowState.SUCCEEDED, f"Expected SUCCEEDED, got {result.final_state}"
    assert result.executed_step_ids == ["step-1", "step-2"]
    print(f"  Final State     : {result.final_state.value}")
    print(f"  Executed Steps  : {result.executed_step_ids}")
    print(f"  Progress Events : {len(events)} ({[e.event_type for e in events]})")
    print(f"  Audit Events    : {len(audits)}")
    print("  [PASS] Scenario A completed cleanly.\n")


def scenario_b_approval_required_workflow(tmp_dir: Path) -> None:
    print("=" * 72)
    print("  SCENARIO B: APPROVAL-REQUIRED WORKFLOW")
    print("=" * 72)
    reset_mock_tools_state()

    executor = WorkflowExecutor(
        tool_registry=ToolRegistry(),
        checkpoint_store=CheckpointStore(tmp_dir / "scen_b_ckpts"),
    )
    service = ProposalService(executor=executor, proposal_store=ProposalStore(tmp_dir / "scen_b_props"))

    proposal = service.create_proposal(
        workflow_id="wf-w4-demo-b",
        title="Audit Report Proposal",
        steps=[
            {
                "step_id": "s1",
                "name": "Inspect Task",
                "tool_name": "mock_task_checker",
                "inputs": {"task_id": "task-audit-101"},
                "is_consequential": False,
            },
            {
                "step_id": "s2",
                "name": "Generate Report",
                "tool_name": "mock_report_generator",
                "inputs": {"title": "Week 4 Final Demo Report"},
                "dependencies": ["s1"],
                "is_consequential": True,
            },
        ],
        granted_scopes=["task:read", "report:write"],
    )
    assert proposal.status == ProposalStatus.PENDING

    blocked = False
    try:
        service.execute_proposal(proposal.proposal_id, granted_scopes=["task:read", "report:write"])
    except ExecutionBlockedError as exc:
        blocked = True
        print(f"  Pending Block   : {exc}")
    assert blocked, "Pending proposal must be blocked before approval"
    assert len(_MOCK_GENERATED_REPORTS) == 0

    approved = service.approve_proposal(proposal.proposal_id, by="release-reviewer", comment="Approved for demo")
    result = service.execute_proposal(proposal.proposal_id, granted_scopes=["task:read", "report:write"])

    assert approved.approval_status.value == "approved"
    assert result.final_state == WorkflowState.SUCCEEDED
    assert len(_MOCK_GENERATED_REPORTS) == 1
    print(f"  Approval Status : {approved.approval_status.value}")
    print(f"  Final State     : {result.final_state.value}")
    print(f"  Mock Reports    : {len(_MOCK_GENERATED_REPORTS)}")
    print("  [PASS] Scenario B completed cleanly.\n")


def scenario_c_failure_scenarios(tmp_dir: Path) -> None:
    print("=" * 72)
    print("  SCENARIO C: FAILURE SCENARIOS (REJECTED APPROVAL & CYCLIC PLAN)")
    print("=" * 72)
    reset_mock_tools_state()

    registry = ToolRegistry()
    spy_calls = []
    for name, orig_fn in list(registry._tools.items()):
        def _wrap(tname, fn):
            return lambda inputs: (spy_calls.append((tname, dict(inputs))), fn(inputs))[1]
        registry._tools[name] = _wrap(name, orig_fn)

    executor = WorkflowExecutor(
        tool_registry=registry,
        checkpoint_store=CheckpointStore(tmp_dir / "scen_c_ckpts"),
    )
    service = ProposalService(executor=executor, proposal_store=ProposalStore(tmp_dir / "scen_c_props"))

    # C1: Rejected approval
    prop = service.create_proposal(
        workflow_id="wf-w4-demo-c-rej",
        title="Rejected Proposal",
        steps=[
            {
                "step_id": "s1",
                "name": "Generate Report",
                "tool_name": "mock_report_generator",
                "inputs": {"title": "Must Not Run"},
                "is_consequential": True,
            }
        ],
        granted_scopes=["report:write"],
    )
    rejected = service.reject_proposal(prop.proposal_id, by="release-reviewer", comment="Rejected in demo")
    assert rejected.status == ProposalStatus.REJECTED

    rej_blocked = False
    try:
        service.execute_proposal(prop.proposal_id, granted_scopes=["report:write"])
    except ExecutionBlockedError as exc:
        rej_blocked = True
        print(f"  Rejected Block  : {exc}")
    assert rej_blocked
    assert len(_MOCK_GENERATED_REPORTS) == 0

    # C2: Cyclic workflow plan
    cyclic_plan = WorkflowPlan.model_construct(
        workflow_id="wf-w4-demo-c-cycle",
        run_id="run-cycle",
        description="Cyclic failure demo",
        steps=[
            WorkflowStep.model_construct(
                step_id="s1",
                name="Step 1",
                tool_name="mock_task_checker",
                inputs={"task_id": "t1"},
                dependencies=["s2"],
                is_consequential=False,
            ),
            WorkflowStep.model_construct(
                step_id="s2",
                name="Step 2",
                tool_name="mock_task_checker",
                inputs={"task_id": "t2"},
                dependencies=["s1"],
                is_consequential=False,
            ),
        ],
    )
    cycle_rejected = False
    try:
        executor.execute(cyclic_plan, granted_scopes=["task:read"])
    except InvalidPlanError as exc:
        cycle_rejected = True
        print(f"  Cycle Rejected  : {exc}")
    assert cycle_rejected
    assert any(a.get("event_type") == "policy_violation" for a in executor.audit_events)
    assert spy_calls == [], f"Expected 0 tool calls on failure scenarios, got {spy_calls}"
    print(f"  Prohibited Calls: {len(spy_calls)} (verified 0)")
    print("  [PASS] Scenario C completed cleanly.\n")


def scenario_d_deterministic_replay(tmp_dir: Path) -> None:
    print("=" * 72)
    print("  SCENARIO D: DETERMINISTIC REPLAY FIXTURE")
    print("=" * 72)
    reset_mock_tools_state()

    fixture_path = Path(__file__).resolve().parent / "tests" / "fixtures" / "replay" / "01_successful_multistep.json"
    fixture = load_replay_fixture(fixture_path)
    run1 = run_replay_fixture(fixture, tmp_dir / "replay_1")
    reset_mock_tools_state()
    run2 = run_replay_fixture(fixture, tmp_dir / "replay_2")

    assert run1 == run2, "Replay runs diverged!"
    assert run1["final_state"] == "succeeded"
    assert len(_MOCK_GENERATED_REPORTS) == 0  # Replay fixture uses deterministic recorded mock outputs
    print(f"  Fixture ID      : {fixture['fixture_id']}")
    print(f"  Final State     : {run1['final_state']}")
    print(f"  Run1 == Run2    : {run1 == run2}")
    print(f"  Step Statuses   : {run1['step_statuses']}")
    print("  [PASS] Scenario D completed cleanly.\n")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="w4_demo_") as tmp:
        tmp_dir = Path(tmp)
        scenario_a_successful_workflow(tmp_dir)
        scenario_b_approval_required_workflow(tmp_dir)
        scenario_c_failure_scenarios(tmp_dir)
        scenario_d_deterministic_replay(tmp_dir)

    print("ALL WEEK 4 FINAL DEMO SCENARIOS PASSED.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[FAIL] Week 4 demo failed: {exc}", file=sys.stderr)
        sys.exit(1)
