"""
Week 3 Demonstration Script — Days 15–18
W4 Agentic Workflow Engine: Checkpoint & Resume, Failed-Step Recovery,
Idempotency Keys, Step-Level Audit Trail, and Progress Events.

No external actions or paid APIs. All mock mode.
"""

from __future__ import annotations

import tempfile
from datetime import timedelta
from pathlib import Path

from agentic_workflow import (
    ApprovalExpiredError,
    CheckpointStore,
    IdempotencyStore,
    ProgressEmitter,
    ProposalService,
    ProposalStore,
    RiskLevel,
    SessionWorkflowPipeline,
    ToolRegistry,
    ToolSpec,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStep,
    derive_idempotency_key,
    reset_mock_tools_state,
)
from agentic_workflow.approval_policy import ExecutionBlockedError
from agentic_workflow.tools import _MOCK_GENERATED_REPORTS


def main() -> None:
    reset_mock_tools_state()
    step1_calls = [0]
    step2_should_fail = [True]

    def mock_step1(inputs):
        step1_calls[0] += 1
        return {"status": "success", "task_id": inputs["task_id"], "simulated": True}

    def mock_step2(inputs):
        if step2_should_fail[0]:
            raise RuntimeError("Simulated transient dependency failure in step-2")
        return {"status": "success", "analyzed": inputs["task_id"], "simulated": True}

    registry = ToolRegistry()
    registry._register(
        ToolSpec(
            name="mock_collect",
            description="Harmless mock data collector",
            input_requirements={"task_id": {"type": "string"}},
            is_consequential=False,
            risk_level=RiskLevel.INFORMATIONAL,
            idempotent=True,
            timeout_seconds=5.0,
            max_retries=0,
            required_scopes=["task:read"],
        ),
        mock_step1,
    )
    registry._register(
        ToolSpec(
            name="mock_analyze",
            description="Harmless mock analyzer",
            input_requirements={"task_id": {"type": "string"}},
            is_consequential=False,
            risk_level=RiskLevel.LOW,
            idempotent=True,
            timeout_seconds=5.0,
            max_retries=0,
            required_scopes=["task:read"],
        ),
        mock_step2,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        ckpt_store = CheckpointStore(Path(tmpdir) / "checkpoints")
        idem_store = IdempotencyStore()
        emitter = ProgressEmitter()

        executor = WorkflowExecutor(
            tool_registry=registry,
            checkpoint_store=ckpt_store,
            idempotency_store=idem_store,
            progress_emitter=emitter,
        )

        plan = WorkflowPlan(
            workflow_id="wf-week3-demo",
            description="Dependent 3-step mock workflow for checkpoint & recovery demo",
            steps=[
                WorkflowStep(
                    step_id="step-1",
                    name="Collect Mock Task",
                    tool_name="mock_collect",
                    inputs={"task_id": "task-audit-101"},
                ),
                WorkflowStep(
                    step_id="step-2",
                    name="Analyze Mock Task",
                    tool_name="mock_analyze",
                    inputs={"task_id": "task-audit-101"},
                    dependencies=["step-1"],
                ),
                WorkflowStep(
                    step_id="step-3",
                    name="Verify Mock Task",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "task-audit-101"},
                    dependencies=["step-2"],
                ),
            ],
        )

        print("=" * 70)
        print("  WEEK 3 DEMO (DAYS 15-18): CHECKPOINT, RECOVERY & IDEMPOTENCY")
        print("=" * 70)

        # 1. Run initial execution (step-1 succeeds, step-2 fails, step-3 skipped)
        res1 = executor.execute(plan, granted_scopes=["task:read"])
        print(f"\n[Phase 1] Initial Run State: {res1.final_state.value}")
        print(f"  Executed steps : {res1.executed_step_ids}")
        print(f"  step-1 calls   : {step1_calls[0]}")

        # 2. Display saved checkpoint
        ckpt = ckpt_store.load("wf-week3-demo")
        assert ckpt is not None
        print("\n[Phase 2] Saved Checkpoint:")
        print(f"  checkpoint_id  : {ckpt.checkpoint_id}")
        print(f"  state          : {ckpt.state.value}")
        print(f"  completed      : {ckpt.completed_step_ids}")
        print(f"  failed_step_id : {ckpt.failed_step_id}")
        print(f"  dependency_map : {ckpt.dependency_state}")
        print(f"  idem_keys      : {ckpt.idempotency_keys}")

        # 3. Resolve failure and resume
        step2_should_fail[0] = False
        res2 = executor.resume("wf-week3-demo", granted_scopes=["task:read"])
        assert res2.final_state == WorkflowState.SUCCEEDED
        assert step1_calls[0] == 1, "step-1 must NOT re-execute on resume"

        print(f"\n[Phase 3] Resumed Run State: {res2.final_state.value}")
        print(f"  Executed steps : {res2.executed_step_ids}")
        print(f"  step-1 calls   : {step1_calls[0]} (verified NOT re-executed)")

        # 4. Demonstrate duplicate execution prevention via idempotency key
        dup_plan = WorkflowPlan(
            workflow_id="wf-week3-demo",
            steps=[
                WorkflowStep(
                    step_id="step-1",
                    name="Collect Mock Task",
                    tool_name="mock_collect",
                    inputs={"task_id": "task-audit-101"},
                )
            ],
        )
        res_dup = executor.execute(dup_plan, granted_scopes=["task:read"])
        assert res_dup.final_state == WorkflowState.SUCCEEDED
        assert step1_calls[0] == 1
        print(f"\n[Phase 4] Duplicate Request Prevention:")
        print(f"  Idempotency key: {derive_idempotency_key('wf-week3-demo', 'step-1')}")
        print(f"  step-1 calls   : {step1_calls[0]} (cached result reused)")

        # 5. Display step-level audit trail
        print(f"\n[Phase 5] Step-Level Audit Trail ({len(executor.audit_events)} events):")
        for ev in executor.audit_events:
            print(
                f"  - {ev['event_type']:28} step={str(ev['step_id']):8} "
                f"status={str(ev['status']):10} key={ev['idempotency_key']}"
            )

        # 6. Display progress events
        prog_events = emitter.get_events("wf-week3-demo")
        print(f"\n[Phase 6] Progress Events ({len(prog_events)} events):")
        for pe in prog_events:
            print(
                f"  - {pe.event_type:20} {pe.completed_steps}/{pe.total_steps} "
                f"({pe.progress_percent:6.2f}%) step={str(pe.step_id):8} | {pe.message}"
            )

        print("\nALL WEEK 3 DEMO CHECKS PASSED.")


def demo_days_19_21() -> None:
    """Demonstrate Days 19-21: Reasoning Proposals, Approval, Rejection, and Expiry."""
    reset_mock_tools_state()
    with tempfile.TemporaryDirectory() as tmpdir:
        emitter = ProgressEmitter()
        executor = WorkflowExecutor(tool_registry=ToolRegistry(), progress_emitter=emitter)
        service = ProposalService(executor=executor, proposal_store=ProposalStore(Path(tmpdir) / "proposals"))

        steps = [
            {
                "step_id": "s1",
                "name": "Inspect Mock Task",
                "tool_name": "mock_task_checker",
                "inputs": {"task_id": "task-audit-101"},
                "expected_output": "Task status",
            },
            {
                "step_id": "s2",
                "name": "Generate Mock Report",
                "tool_name": "mock_report_generator",
                "inputs": {"title": "Week 3 Proposal Demo Report"},
                "dependencies": ["s1"],
                "is_consequential": True,
                "expected_output": "Mock report ID",
            },
        ]

        print("\n" + "=" * 70)
        print("  WEEK 3 DEMO (DAYS 19-21): REASONING PROPOSALS & APPROVALS")
        print("=" * 70)

        # 1. Approved proposal flow
        p1 = service.create_proposal(
            workflow_id="wf-prop-approved",
            title="Approved Proposal Flow",
            steps=steps,
            granted_scopes=["task:read", "report:write"],
        )
        print(f"\n[Proposal 1] Created: {p1.proposal_id} (validation={p1.validation_passed}, status={p1.status.value})")
        for st in p1.steps:
            print(f"  - {st.step_id}: {st.name} (tool={st.tool_name}, deps={st.dependencies})")

        try:
            service.execute_proposal(p1.proposal_id, granted_scopes=["task:read", "report:write"])
            raise AssertionError("Pending proposal must not execute!")
        except ExecutionBlockedError as exc:
            print(f"  [Blocked while pending] {exc}")

        service.approve_proposal(p1.proposal_id, by="Suhani A (Reviewer)", comment="Approved for demo")
        res1 = service.execute_proposal(p1.proposal_id, granted_scopes=["task:read", "report:write"])
        assert res1.final_state == WorkflowState.SUCCEEDED
        assert len(_MOCK_GENERATED_REPORTS) == 1
        print(f"  [Executed after approval] state={res1.final_state.value}, reports={len(_MOCK_GENERATED_REPORTS)}")

        # 2. Rejected proposal flow
        reset_mock_tools_state()
        p2 = service.create_proposal(
            workflow_id="wf-prop-rejected",
            title="Rejected Proposal Flow",
            steps=steps,
            granted_scopes=["task:read", "report:write"],
        )
        service.reject_proposal(p2.proposal_id, by="Suhani A (Reviewer)", comment="Rejected for demo")
        try:
            service.execute_proposal(p2.proposal_id, granted_scopes=["task:read", "report:write"])
            raise AssertionError("Rejected proposal must not execute!")
        except ExecutionBlockedError as exc:
            print(f"\n[Proposal 2 - Rejected] Blocked as expected: {exc}")
        assert len(_MOCK_GENERATED_REPORTS) == 0
        print(f"  Mock reports generated: {len(_MOCK_GENERATED_REPORTS)} (verified 0)")

        # 3. Expired proposal flow (deterministic clock backdate)
        p3 = service.create_proposal(
            workflow_id="wf-prop-expired",
            title="Expired Proposal Flow",
            steps=steps,
            granted_scopes=["task:read", "report:write"],
            ttl_seconds=60,
        )
        service.approval_manager._created_at_map[p3.approval_id] -= timedelta(seconds=120)
        try:
            service.execute_proposal(p3.proposal_id, granted_scopes=["task:read", "report:write"])
            raise AssertionError("Expired proposal must not execute!")
        except ApprovalExpiredError as exc:
            print(f"\n[Proposal 3 - Expired] Blocked as expected: {exc}")
        assert len(_MOCK_GENERATED_REPORTS) == 0

        print("\nALL DAYS 19-21 PROPOSAL DEMO CHECKS PASSED.")


def demo_end_to_end_session_pipeline() -> None:
    """Demonstrate full Audio/STT -> Reasoning -> Proposal -> Approval -> Execution flow."""
    from src.repositories.session_repository import InMemorySessionRepository
    reset_mock_tools_state()
    with tempfile.TemporaryDirectory() as tmpdir:
        ex = WorkflowExecutor(
            tool_registry=ToolRegistry(),
            checkpoint_store=CheckpointStore(Path(tmpdir) / "ckpts"),
        )
        svc = ProposalService(executor=ex, proposal_store=ProposalStore(Path(tmpdir) / "props"))
        sessions = InMemorySessionRepository()
        pipeline = SessionWorkflowPipeline(proposal_service=svc, sessions=sessions)

        sess = sessions.create(metadata={"demo": "e2e"})
        audio_transcript = pipeline.transcribe_mock_audio(fixture_name="A")
        print("\n" + "=" * 70)
        print("  END-TO-END SESSION DEMO: AUDIO -> STT -> REASONING -> PROPOSAL -> EXEC")
        print("=" * 70)
        print(f"  Session ID        : {sess.session_id}")
        print(f"  Mock STT Output   : {audio_transcript}")

        out = pipeline.process_session_transcript(
            session_id=sess.session_id,
            transcript="Move these files into the archive folder",
            granted_scopes=["task:read", "report:write"],
        )
        pid = out["proposal"]["proposal_id"]
        print(f"  Reasoning Action  : {out['reasoning_result']['action_type']} (risk={out['reasoning_result']['risk_level']})")
        print(f"  Created Proposal  : {pid} (status={out['proposal']['approval_status']})")

        pipeline.approve_session_proposal(sess.session_id, pid, by="Suhani A (Demo)", comment="Verified")
        exec_res = pipeline.execute_session_proposal(sess.session_id, pid, granted_scopes=["task:read", "report:write"])
        assert exec_res["result"]["final_state"] == "succeeded"
        print(f"  Final Exec State  : {exec_res['result']['final_state']}")
        print(f"  Session Events    : {[e.event_type for e in sessions.get(sess.session_id).events]}")
        print("\nALL END-TO-END SESSION PIPELINE CHECKS PASSED.")


if __name__ == "__main__":
    main()
    demo_days_19_21()
    demo_end_to_end_session_pipeline()
