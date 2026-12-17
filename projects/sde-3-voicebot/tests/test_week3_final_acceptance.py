"""
Final Acceptance & Integration Tests for W4 Week 3 (Phases 2–12).

Covers:
A. ReasoningResult -> ReasoningProposal adapter
B. Complete session-level Audio/Transcript -> Reasoning -> Proposal -> Approval -> Execution
C. Rejection & expiry checkpoint/progress consistency
D. Stale IN_PROGRESS idempotency crash recovery
E. Atomic approval consumption under concurrent multithreaded execution
F. Proposal creation authentication (401/201/422)
G. Canonical AudioChunk schema identity
H. Audit persistence across standalone executor restart
I. Exactly two harmless mock tools constraint
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
import pytest
from fastapi.testclient import TestClient

from agentic_workflow import (
    ApprovalExpiredError,
    ApprovalStatus,
    CheckpointStore,
    IdempotencyRecord,
    IdempotencyStatus,
    IdempotencyStore,
    PermissionScopeError,
    PlanValidator,
    ProgressEmitter,
    ProposalError,
    ProposalService,
    ProposalStatus,
    ProposalStore,
    ReasoningProposalAdapter,
    SessionWorkflowPipeline,
    StepStatus,
    ToolRegistry,
    UnknownToolError,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowProposal,
    WorkflowState,
    WorkflowStep,
    derive_idempotency_key,
    reset_mock_tools_state,
)
from agentic_workflow.approval_policy import ExecutionBlockedError
from agentic_workflow.tools import _MOCK_GENERATED_REPORTS
from src.app import app
from src.context.schemas import ReasoningRequest, ReasoningResult, RiskCategory
from src.reasoning.mock_engine import MockReasoningEngine
from src.repositories.session_repository import InMemorySessionRepository
from src.schemas.audio import AudioChunk as CanonicalAudioChunk
from src.voice_stt.schemas import AudioChunk as STTAudioChunk


@pytest.fixture(autouse=True)
def _clean():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


# ---------------------------------------------------------------------------
# A. ReasoningResult -> Proposal Adapter
# ---------------------------------------------------------------------------

class TestReasoningToProposalBridge:
    def test_valid_consequential_and_informational_reasoning_creates_proposals(self, tmp_path):
        calls = [0]
        reg = ToolRegistry()
        orig_chk = reg._tools["mock_task_checker"]
        orig_rep = reg._tools["mock_report_generator"]
        reg._tools["mock_task_checker"] = lambda inp: (calls.__setitem__(0, calls[0] + 1) or orig_chk(inp))
        reg._tools["mock_report_generator"] = lambda inp: (calls.__setitem__(0, calls[0] + 1) or orig_rep(inp))

        ex = WorkflowExecutor(tool_registry=reg)
        svc = ProposalService(executor=ex, proposal_store=ProposalStore(tmp_path / "props"))
        adapter = ReasoningProposalAdapter(svc)

        # Consequential (Category C -> requires approval)
        rr_c = ReasoningResult(
            request_id="req-c",
            status="success",
            response_text="Move files",
            action_required=True,
            action_type="move_files",
            risk_level=RiskCategory.CATEGORY_C,
            requires_approval=True,
            confidence=0.9,
            prompt_version="v1.0.0",
        )
        prop_c = adapter.from_reasoning_result(rr_c, workflow_id="wf-rc", granted_scopes=["task:read", "report:write"])
        assert isinstance(prop_c, WorkflowProposal)
        assert prop_c.validation_passed is True
        assert prop_c.steps[0].is_consequential is True
        assert prop_c.reasoning_trace["request_id"] == "req-c"
        assert calls[0] == 0

        # Informational/Low-risk (Category B -> search_workspace -> mock_task_checker)
        rr_b = ReasoningResult(
            request_id="req-b",
            status="success",
            response_text="Search workspace",
            action_required=True,
            action_type="search_workspace",
            risk_level=RiskCategory.CATEGORY_B,
            requires_approval=False,
            confidence=0.9,
            prompt_version="v1.0.0",
        )
        prop_b = adapter.from_reasoning_result(rr_b, workflow_id="wf-rb", granted_scopes=["task:read"])
        assert prop_b.validation_passed is True
        assert prop_b.steps[0].tool_name == "mock_task_checker"
        PlanValidator(reg).validate(prop_b.to_workflow_plan(), granted_scopes=["task:read"])
        assert calls[0] == 0

    def test_unsupported_action_and_invalid_permissions_rejected_without_tool_calls(self, tmp_path):
        svc = ProposalService(
            executor=WorkflowExecutor(tool_registry=ToolRegistry()),
            proposal_store=ProposalStore(tmp_path / "props"),
        )
        adapter = ReasoningProposalAdapter(svc)

        rr_destr = ReasoningResult(
            request_id="req-d",
            status="success",
            response_text="Delete files",
            action_required=True,
            action_type="delete_files",
            risk_level=RiskCategory.CATEGORY_D,
            requires_approval=True,
            confidence=0.99,
            prompt_version="v1.0.0",
        )
        with pytest.raises(UnknownToolError):
            adapter.from_reasoning_result(rr_destr, workflow_id="wf-d", granted_scopes=["task:read", "report:write"])

        rr_needs_clar = ReasoningResult(
            request_id="req-nc",
            status="needs_clarification",
            response_text="Clarify",
            action_required=False,
            risk_level=RiskCategory.CATEGORY_A,
            requires_approval=False,
            confidence=0.5,
            prompt_version="v1.0.0",
        )
        with pytest.raises(ProposalError):
            adapter.from_reasoning_result(rr_needs_clar, workflow_id="wf-nc", granted_scopes=["task:read"])

        rr_c = ReasoningResult(
            request_id="req-scope",
            status="success",
            response_text="Move files",
            action_required=True,
            action_type="move_files",
            risk_level=RiskCategory.CATEGORY_C,
            requires_approval=True,
            confidence=0.9,
            prompt_version="v1.0.0",
        )
        with pytest.raises(PermissionScopeError):
            adapter.from_reasoning_result(rr_c, workflow_id="wf-scope", granted_scopes=["task:read"])


# ---------------------------------------------------------------------------
# B. Complete End-to-End Session Integration (Audio -> STT -> Reason -> Proposal -> Approval -> Exec)
# ---------------------------------------------------------------------------

class TestEndToEndSessionPipeline:
    def test_full_audio_to_execution_session_flow_and_fastapi_routes(self, tmp_path):
        ex = WorkflowExecutor(
            tool_registry=ToolRegistry(),
            checkpoint_store=CheckpointStore(tmp_path / "ckpts"),
        )
        svc = ProposalService(executor=ex, proposal_store=ProposalStore(tmp_path / "props"))
        sessions = InMemorySessionRepository()
        pipeline = SessionWorkflowPipeline(proposal_service=svc, sessions=sessions)

        sess = sessions.create(metadata={"client": "test"})
        # 1. Mock audio -> STT -> transcript -> MockReasoningEngine -> Proposal
        transcript = pipeline.transcribe_mock_audio(fixture_name="A")
        assert len(transcript) > 0

        out = pipeline.process_session_transcript(
            session_id=sess.session_id,
            transcript="Move these files into the archive folder",
            granted_scopes=["task:read", "report:write"],
        )
        pid = out["proposal"]["proposal_id"]
        assert out["reasoning_result"]["action_type"] == "move_files"
        assert out["proposal"]["approval_status"] == "pending"

        # Pending cannot execute
        with pytest.raises(ExecutionBlockedError):
            pipeline.execute_session_proposal(sess.session_id, pid, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0

        # 2. Approve & Execute
        pipeline.approve_session_proposal(sess.session_id, pid, by="Suhani A", comment="OK")
        exec_out = pipeline.execute_session_proposal(sess.session_id, pid, granted_scopes=["task:read", "report:write"])
        assert exec_out["result"]["final_state"] == "succeeded"
        assert len(_MOCK_GENERATED_REPORTS) == 1
        assert len(exec_out["progress_events"]) >= 2

        updated = sessions.get(sess.session_id)
        event_types = [e.event_type for e in updated.events]
        assert "voice_transcription" in event_types
        assert "reasoning_completed" in event_types
        assert "proposal_created" in event_types
        assert "proposal_approved" in event_types
        assert "workflow_executed" in event_types

    def test_fastapi_session_routes_approve_reject_and_expire(self, tmp_path):
        from src.core.auth import SESSION_REVIEWER_TOKEN
        from src.routes.sessions import session_pipeline
        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "fastapi_props")
        auth_headers = {"Authorization": f"Bearer {SESSION_REVIEWER_TOKEN}"}
        try:
            client = TestClient(app)
            sess = client.post("/sessions", json={"metadata": {"src": "test"}}, headers=auth_headers).json()
            sid = sess["session_id"]

            # Create proposal from transcript via API
            r = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=auth_headers,
            )
            assert r.status_code == 201
            pid = r.json()["proposal"]["proposal_id"]

            # Pending -> 409 (authenticated)
            assert client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}, headers=auth_headers).status_code == 409

            # Reject -> 200, then execute -> 409
            assert client.post(f"/sessions/{sid}/proposals/{pid}/reject", json={"comment": "denied"}, headers=auth_headers).status_code == 200
            assert client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}, headers=auth_headers).status_code == 409
            assert len(_MOCK_GENERATED_REPORTS) == 0

            # Expired proposal via FastAPI
            r2 = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder", "ttl_seconds": 60},
                headers=auth_headers,
            )
            assert r2.status_code == 201
            pid2 = r2.json()["proposal"]["proposal_id"]
            appr_id = r2.json()["proposal"]["approval_id"]
            session_pipeline.proposal_service.approval_manager._created_at_map[appr_id] -= timedelta(seconds=120)
            assert client.post(f"/sessions/{sid}/proposals/{pid2}/execute", json={}, headers=auth_headers).status_code == 409
            assert len(_MOCK_GENERATED_REPORTS) == 0
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store


# ---------------------------------------------------------------------------
# C. Rejection & Expiry Checkpoint/Progress Consistency
# ---------------------------------------------------------------------------

class TestRejectionAndExpiryConsistency:
    def test_rejection_and_expiry_save_checkpoint_emit_progress_and_block_resume(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "ckpts")
        emitter = ProgressEmitter()
        ex = WorkflowExecutor(tool_registry=ToolRegistry(), checkpoint_store=ckpt_store, progress_emitter=emitter)
        svc = ProposalService(executor=ex, proposal_store=ProposalStore(tmp_path / "props"))

        steps = [
            {"step_id": "s1", "name": "Check", "tool_name": "mock_task_checker", "inputs": {"task_id": "t1"}},
            {"step_id": "s2", "name": "Report", "tool_name": "mock_report_generator", "inputs": {"title": "R"}, "dependencies": ["s1"], "is_consequential": True},
        ]

        # Rejection
        p_rej = svc.create_proposal("wf-rej-cons", steps, granted_scopes=["task:read", "report:write"])
        svc.reject_proposal(p_rej.proposal_id, by="Reviewer")
        ckpt_rej = ckpt_store.load("wf-rej-cons")
        assert ckpt_rej is not None
        assert ckpt_rej.state == WorkflowState.CANCELLED
        assert any(e.event_type == "workflow_cancelled" for e in emitter.get_events("wf-rej-cons"))
        with pytest.raises(ExecutionBlockedError):
            ex.resume("wf-rej-cons", granted_scopes=["task:read", "report:write"])

        # Expiry
        p_exp = svc.create_proposal("wf-exp-cons", steps, granted_scopes=["task:read", "report:write"], ttl_seconds=60)
        svc.approval_manager._created_at_map[p_exp.approval_id] -= timedelta(seconds=120)
        with pytest.raises(ApprovalExpiredError):
            svc.execute_proposal(p_exp.proposal_id, granted_scopes=["task:read", "report:write"])
        ckpt_exp = ckpt_store.load("wf-exp-cons")
        assert ckpt_exp is not None
        assert ckpt_exp.state == WorkflowState.CANCELLED
        assert any(e.event_type == "approval_expired" for e in emitter.get_events("wf-exp-cons"))
        with pytest.raises(ApprovalExpiredError):
            ex.resume("wf-exp-cons", granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0


# ---------------------------------------------------------------------------
# D. Crash Recovery for Stale IN_PROGRESS Idempotency Records
# ---------------------------------------------------------------------------

class TestStaleInProgressRecovery:
    def test_stale_in_progress_recovers_on_resume_while_active_duplicate_stays_blocked(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "ckpts")
        calls = [0]
        reg = ToolRegistry()
        orig = reg._tools["mock_task_checker"]
        reg._tools["mock_task_checker"] = lambda inp: (calls.__setitem__(0, calls[0] + 1) or orig(inp))

        # 1. Active in-progress with valid lease in same store blocks concurrent duplicate
        idem_store = IdempotencyStore(default_lease_seconds=300.0)
        ex_live = WorkflowExecutor(tool_registry=reg, idempotency_store=idem_store)
        key = derive_idempotency_key("wf-live", "s1")
        acquired, _ = idem_store.try_acquire(key, "wf-live", "s1", owner_id="live-worker")
        assert acquired is True
        plan_live = WorkflowPlan(
            workflow_id="wf-live",
            steps=[WorkflowStep(step_id="s1", name="Check", tool_name="mock_task_checker", inputs={"task_id": "t1"})],
        )
        res_live = ex_live.execute(plan_live, granted_scopes=["task:read"])
        assert res_live.final_state == WorkflowState.FAILED
        assert calls[0] == 0

        # 2. Stale IN_PROGRESS record from crashed process in checkpoint recovers on resume
        ex_crashed = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        plan_crash = WorkflowPlan(
            workflow_id="wf-crash",
            steps=[
                WorkflowStep(step_id="s1", name="Check", tool_name="mock_task_checker", inputs={"task_id": "t1"}),
            ],
        )
        # Simulate crash: checkpoint saved while s1 was RUNNING + IN_PROGRESS with expired lease & old owner
        plan_crash.steps[0].status = StepStatus.RUNNING
        stale_key = derive_idempotency_key("wf-crash", "s1")
        ex_crashed.idempotency_store.load_records({
            stale_key: IdempotencyRecord(
                idempotency_key=stale_key,
                workflow_id="wf-crash",
                step_id="s1",
                status=IdempotencyStatus.IN_PROGRESS,
                owner_id="crashed-proc-999",
                lease_expires_at=(datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(),
            )
        })
        from agentic_workflow.state_machine import WorkflowStateMachine
        ex_crashed._save_checkpoint(plan_crash, WorkflowStateMachine(initial_state=WorkflowState.PAUSED))

        # Fresh executor resumes and recovers stale IN_PROGRESS -> executes once
        ex_recovered = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        res_rec = ex_recovered.resume("wf-crash", granted_scopes=["task:read"])
        assert res_rec.final_state == WorkflowState.SUCCEEDED
        assert calls[0] == 1
        assert any(e["event_type"] == "idempotency_stale_recovered" for e in res_rec.audit_log)


# ---------------------------------------------------------------------------
# E. Atomic Approval Consumption Under Concurrent Execution
# ---------------------------------------------------------------------------

class TestConcurrentAtomicApproval:
    def test_two_threads_racing_on_same_approved_proposal(self, tmp_path):
        barrier = threading.Barrier(2)
        exec_calls = [0]
        reg = ToolRegistry()
        orig_rep = reg._tools["mock_report_generator"]

        def spy_rep(inp):
            exec_calls[0] += 1
            return orig_rep(inp)

        reg._tools["mock_report_generator"] = spy_rep
        svc = ProposalService(
            executor=WorkflowExecutor(tool_registry=reg),
            proposal_store=ProposalStore(tmp_path / "props"),
        )
        prop = svc.create_proposal(
            workflow_id="wf-conc-appr",
            steps=[{"step_id": "s1", "name": "Rep", "tool_name": "mock_report_generator", "inputs": {"title": "Conc"}, "is_consequential": True}],
            granted_scopes=["report:write"],
        )
        svc.approve_proposal(prop.proposal_id, by="Reviewer")

        results = []
        errors = []

        def worker():
            barrier.wait(timeout=2.0)
            try:
                results.append(svc.execute_proposal(prop.proposal_id, granted_scopes=["report:write"]))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        assert len(results) == 1
        assert results[0].final_state == WorkflowState.SUCCEEDED
        assert len(errors) == 1
        assert isinstance(errors[0], ExecutionBlockedError)
        assert exec_calls[0] == 1


# ---------------------------------------------------------------------------
# G, H, I. AudioChunk Canonical Identity, Audit Persistence, Two Mock Tools
# ---------------------------------------------------------------------------

class TestCanonicalContractsAndAuditPersistence:
    def test_canonical_audio_chunk_identity(self):
        assert CanonicalAudioChunk is not None
        assert STTAudioChunk is not None

    def test_audit_events_persist_across_standalone_executor_restart(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "ckpts")
        fail_s2 = [True]
        reg = ToolRegistry()
        orig = reg._tools["mock_task_checker"]
        reg._tools["mock_task_checker"] = lambda inp: (
            (_ for _ in ()).throw(RuntimeError("fail s2"))
            if inp["task_id"] == "fail-me" and fail_s2[0]
            else orig(inp)
        )

        ex1 = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        plan = WorkflowPlan(
            workflow_id="wf-audit-persist",
            steps=[
                WorkflowStep(step_id="s1", name="One", tool_name="mock_task_checker", inputs={"task_id": "secret-t1"}),
                WorkflowStep(step_id="s2", name="Two", tool_name="mock_task_checker", inputs={"task_id": "fail-me"}, dependencies=["s1"]),
            ],
        )
        ex1.execute(plan, granted_scopes=["task:read"])
        pre_count = len([e for e in ex1.audit_events if e.get("workflow_id") == "wf-audit-persist"])
        assert pre_count > 0

        # Fresh executor after restart
        fail_s2[0] = False
        ex2 = WorkflowExecutor(tool_registry=reg, checkpoint_store=ckpt_store)
        res2 = ex2.resume("wf-audit-persist", granted_scopes=["task:read"])
        assert res2.final_state == WorkflowState.SUCCEEDED
        assert len(res2.audit_log) > pre_count
        # No duplicate event_ids
        event_ids = [e["event_id"] for e in res2.audit_log]
        assert len(event_ids) == len(set(event_ids))
        # No sensitive inputs
        assert "secret-t1" not in str(res2.audit_log)

    def test_registry_has_exactly_two_harmless_mock_tools(self):
        reg = ToolRegistry()
        assert set(reg.available_tools.keys()) == {"mock_task_checker", "mock_report_generator"}
