"""
Regression tests for Week 3 Final Review Findings:
1. Session Authentication & Authorization (401 / 403 / verified identity)
2. Session-to-Proposal Ownership (cross-session isolation + persistence across restarts)
3. Legacy Executor Rejection Consistency (checkpoint, progress event, resume block)
4. Multi-Step Session Workflow (dependency order, checkpoint/resume, failed-step recovery, idempotency)
"""

from __future__ import annotations

import base64
from datetime import timedelta
from pathlib import Path
import zipfile
import pytest
from starlette.testclient import TestClient

from agentic_workflow import (
    ApprovalStatus,
    CheckpointStore,
    ExecutionBlockedError,
    IdempotencyStore,
    ProgressEmitter,
    ProposalService,
    ProposalStore,
    SessionWorkflowPipeline,
    StepStatus,
    ToolRegistry,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStep,
    reset_mock_tools_state,
)
from agentic_workflow.proposals import SessionOwnershipError
from agentic_workflow.tools import _MOCK_GENERATED_REPORTS
from src.app import app
from src.core.auth import SESSION_REVIEWER_TOKEN, SESSION_VIEWER_TOKEN
from src.repositories.session_repository import InMemorySessionRepository


@pytest.fixture(autouse=True)
def _reset_mocks():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


def _reviewer_headers():
    return {"Authorization": f"Bearer {SESSION_REVIEWER_TOKEN}"}


def _viewer_headers():
    return {"Authorization": f"Bearer {SESSION_VIEWER_TOKEN}"}


# ---------------------------------------------------------------------------
# Phase 2: Session Authentication, Authorization & Ownership
# ---------------------------------------------------------------------------

class TestSessionAuthAndOwnership:
    def test_unauthenticated_approve_reject_execute_return_401(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "auth_401")
        try:
            client = TestClient(app)
            sid = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]
            r = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=_reviewer_headers(),
            )
            assert r.status_code == 201
            pid = r.json()["proposal"]["proposal_id"]

            assert client.post(f"/sessions/{sid}/proposals/{pid}/approve", json={}).status_code == 401
            assert client.post(f"/sessions/{sid}/proposals/{pid}/reject", json={}).status_code == 401
            assert client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}).status_code == 401
            # Invalid bearer token also returns 401
            bad_headers = {"Authorization": "Bearer invalid-token"}
            assert client.post(f"/sessions/{sid}/proposals/{pid}/approve", json={}, headers=bad_headers).status_code == 401
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store

    def test_authenticated_unauthorized_user_returns_403(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "auth_403")
        try:
            client = TestClient(app)
            sid = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]
            pid = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=_reviewer_headers(),
            ).json()["proposal"]["proposal_id"]

            assert client.post(f"/sessions/{sid}/proposals/{pid}/approve", json={}, headers=_viewer_headers()).status_code == 403
            assert client.post(f"/sessions/{sid}/proposals/{pid}/reject", json={}, headers=_viewer_headers()).status_code == 403
            assert client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}, headers=_viewer_headers()).status_code == 403
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store

    def test_authorized_user_approves_and_server_ignores_spoofed_body_actor(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "auth_ok")
        try:
            client = TestClient(app)
            sid = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]
            pid = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=_reviewer_headers(),
            ).json()["proposal"]["proposal_id"]

            # Attempt to spoof 'by' in request body
            resp = client.post(
                f"/sessions/{sid}/proposals/{pid}/approve",
                json={"by": "spoofed-attacker", "comment": "lgtm"},
                headers=_reviewer_headers(),
            )
            assert resp.status_code == 200
            sess_events = client.get(f"/sessions/{sid}").json()["events"]
            approved_ev = [e for e in sess_events if e["event_type"] == "proposal_approved"][-1]
            assert approved_ev["payload"]["approved_by"] == "Suhani A (local-reviewer)"
            assert approved_ev["payload"]["approved_by"] != "spoofed-attacker"

            exec_resp = client.post(
                f"/sessions/{sid}/proposals/{pid}/execute",
                json={},
                headers=_reviewer_headers(),
            )
            assert exec_resp.status_code == 200
            assert exec_resp.json()["result"]["final_state"] == "succeeded"
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store

    def test_cross_session_access_blocked_and_ownership_persists_across_restart(self, tmp_path):
        from src.routes.sessions import session_pipeline

        prop_dir = tmp_path / "ownership_props"
        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(prop_dir)
        try:
            client = TestClient(app)
            sid_a = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]
            sid_b = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]

            pid_b = client.post(
                f"/sessions/{sid_b}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=_reviewer_headers(),
            ).json()["proposal"]["proposal_id"]

            # Session A cannot approve, reject, or execute Session B's proposal
            assert client.post(f"/sessions/{sid_a}/proposals/{pid_b}/approve", json={}, headers=_reviewer_headers()).status_code == 403
            assert client.post(f"/sessions/{sid_a}/proposals/{pid_b}/reject", json={}, headers=_reviewer_headers()).status_code == 403
            assert client.post(f"/sessions/{sid_a}/proposals/{pid_b}/execute", json={}, headers=_reviewer_headers()).status_code == 403

            # Approve legitimately via Session B
            assert client.post(f"/sessions/{sid_b}/proposals/{pid_b}/approve", json={}, headers=_reviewer_headers()).status_code == 200
            # Session A still cannot execute Session B's approved proposal
            assert client.post(f"/sessions/{sid_a}/proposals/{pid_b}/execute", json={}, headers=_reviewer_headers()).status_code == 403

            # Simulate application restart: new repository + new ProposalService + new SessionWorkflowPipeline
            restarted_sessions = InMemorySessionRepository()
            restarted_sessions.create(session_id=sid_a)
            restarted_sessions.create(session_id=sid_b)
            restarted_service = ProposalService(proposal_store=ProposalStore(prop_dir))
            restarted_pipeline = SessionWorkflowPipeline(
                proposal_service=restarted_service,
                sessions=restarted_sessions,
            )

            with pytest.raises(SessionOwnershipError):
                restarted_pipeline.execute_session_proposal(sid_a, pid_b)
            # Legitimate owner Session B can still execute after restart
            res = restarted_pipeline.execute_session_proposal(
                sid_b, pid_b, granted_scopes=["task:read", "report:write"]
            )
            assert res["result"]["final_state"] == "succeeded"
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store

    def test_session_proposal_lifecycle_ttl_duplicate_approve_and_duplicate_execute(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "lifecycle_props")
        try:
            client = TestClient(app)
            sid = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]

            # 1. Fresh proposal with long TTL (3600s) -> pending blocks execution
            r1 = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder", "ttl_seconds": 3600},
                headers=_reviewer_headers(),
            )
            assert r1.status_code == 201
            pid1 = r1.json()["proposal"]["proposal_id"]
            assert client.post(f"/sessions/{sid}/proposals/{pid1}/execute", json={}, headers=_reviewer_headers()).status_code == 409
            assert len(_MOCK_GENERATED_REPORTS) == 0

            # 2. Approve succeeds (200), duplicate approve returns 409
            assert client.post(f"/sessions/{sid}/proposals/{pid1}/approve", json={}, headers=_reviewer_headers()).status_code == 200
            assert client.post(f"/sessions/{sid}/proposals/{pid1}/approve", json={}, headers=_reviewer_headers()).status_code == 409

            # 3. Execute succeeds (200), duplicate execute returns 409 without re-running tool
            exec1 = client.post(f"/sessions/{sid}/proposals/{pid1}/execute", json={}, headers=_reviewer_headers())
            assert exec1.status_code == 200
            assert exec1.json()["result"]["final_state"] == "succeeded"
            assert len(_MOCK_GENERATED_REPORTS) == 1
            assert client.post(f"/sessions/{sid}/proposals/{pid1}/execute", json={}, headers=_reviewer_headers()).status_code == 409
            assert len(_MOCK_GENERATED_REPORTS) == 1

            # 4. Rejected proposal cannot execute
            r2 = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder", "ttl_seconds": 3600},
                headers=_reviewer_headers(),
            )
            assert r2.status_code == 201
            pid2 = r2.json()["proposal"]["proposal_id"]
            assert client.post(f"/sessions/{sid}/proposals/{pid2}/reject", json={}, headers=_reviewer_headers()).status_code == 200
            assert client.post(f"/sessions/{sid}/proposals/{pid2}/execute", json={}, headers=_reviewer_headers()).status_code == 409
            assert len(_MOCK_GENERATED_REPORTS) == 1

            # 5. Expired approval cannot be approved or executed
            r3 = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder", "ttl_seconds": 60},
                headers=_reviewer_headers(),
            )
            assert r3.status_code == 201
            pid3 = r3.json()["proposal"]["proposal_id"]
            appr3 = r3.json()["proposal"]["approval_id"]
            session_pipeline.proposal_service.approval_manager._created_at_map[appr3] -= timedelta(seconds=120)
            assert client.post(f"/sessions/{sid}/proposals/{pid3}/approve", json={}, headers=_reviewer_headers()).status_code == 409
            assert client.post(f"/sessions/{sid}/proposals/{pid3}/execute", json={}, headers=_reviewer_headers()).status_code == 409
            assert len(_MOCK_GENERATED_REPORTS) == 1
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store


# ---------------------------------------------------------------------------
# Phase 3: Legacy Rejection Consistency (Direct WorkflowExecutor)
# ---------------------------------------------------------------------------

class TestLegacyExecutorRejectionConsistency:
    def test_reject_request_then_execute_saves_checkpoint_emits_progress_and_blocks_resume(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "legacy_ckpts")
        emitter = ProgressEmitter()
        executor = WorkflowExecutor(
            tool_registry=ToolRegistry(),
            checkpoint_store=ckpt_store,
            progress_emitter=emitter,
        )

        step1 = WorkflowStep(
            step_id="step-1",
            name="Generate Report",
            tool_name="mock_report_generator",
            inputs={"title": "Legacy Rejection Test"},
            is_consequential=True,
        )
        step2 = WorkflowStep(
            step_id="step-2",
            name="Downstream Check",
            tool_name="mock_task_checker",
            inputs={"task_id": "t-downstream"},
            dependencies=["step-1"],
            is_consequential=False,
        )
        plan = WorkflowPlan(workflow_id="wf-legacy-reject", steps=[step1, step2])

        # Initial execute pauses at AWAITING_APPROVAL
        res1 = executor.execute(plan, granted_scopes=["task:read", "report:write"])
        assert res1.final_state == WorkflowState.AWAITING_APPROVAL
        req = executor.get_approval_request_for_step("wf-legacy-reject", "step-1")
        assert req is not None

        # Legacy reject_request followed by execute()
        executor.reject_request(req.approval_id, by="legacy-reviewer", comment="No")
        res2 = executor.execute(plan, granted_scopes=["task:read", "report:write"])

        assert res2.final_state == WorkflowState.CANCELLED
        assert len(_MOCK_GENERATED_REPORTS) == 0
        assert step2.status == StepStatus.PENDING

        # Terminal checkpoint saved
        ckpt = ckpt_store.load("wf-legacy-reject")
        assert ckpt is not None
        assert ckpt.state == WorkflowState.CANCELLED

        # Canonical progress event emitted exactly once (no duplicate workflow_cancelled)
        events = emitter.get_events("wf-legacy-reject")
        cancelled_events = [e for e in events if e.event_type == "workflow_cancelled"]
        assert len(cancelled_events) == 1

        # Audit trail contains rejected + execution_blocked
        audit_types = [a["event_type"] for a in executor.audit_events if a.get("workflow_id") == "wf-legacy-reject"]
        assert "rejected" in audit_types
        assert "execution_blocked" in audit_types

        # Resume cannot restart a rejected workflow
        with pytest.raises(ExecutionBlockedError):
            executor.resume("wf-legacy-reject", granted_scopes=["task:read", "report:write"])

    def test_approved_legacy_workflow_still_succeeds(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "legacy_ok_ckpts")
        executor = WorkflowExecutor(tool_registry=ToolRegistry(), checkpoint_store=ckpt_store)
        step1 = WorkflowStep(
            step_id="step-1",
            name="Generate Report",
            tool_name="mock_report_generator",
            inputs={"title": "Legacy Approved Test"},
            is_consequential=True,
        )
        plan = WorkflowPlan(workflow_id="wf-legacy-approve", steps=[step1])

        res1 = executor.execute(plan, granted_scopes=["report:write"])
        assert res1.final_state == WorkflowState.AWAITING_APPROVAL
        req = executor.get_approval_request_for_step("wf-legacy-approve", "step-1")
        executor.approve_request(req.approval_id, by="legacy-reviewer")

        res2 = executor.execute(plan, granted_scopes=["report:write"])
        assert res2.final_state == WorkflowState.SUCCEEDED
        assert len(_MOCK_GENERATED_REPORTS) == 1


# ---------------------------------------------------------------------------
# Phase 4: Multi-Step Session Workflow, Recovery & Idempotency
# ---------------------------------------------------------------------------

class TestMultiStepSessionWorkflow:
    def test_multi_step_session_api_dependency_order_and_validation(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        orig_ckpt = session_pipeline.proposal_service.executor.checkpoint_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "ms_props")
        session_pipeline.proposal_service.executor.checkpoint_store = CheckpointStore(tmp_path / "ms_ckpts")
        try:
            client = TestClient(app)
            sid = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]

            # Invalid dependency plan is rejected at creation (422)
            bad_resp = client.post(
                f"/sessions/{sid}/proposals/multi-step",
                json={
                    "title": "Bad Plan",
                    "steps": [
                        {
                            "step_id": "s2",
                            "name": "Report",
                            "tool_name": "mock_report_generator",
                            "inputs": {"title": "R"},
                            "dependencies": ["missing-step"],
                            "is_consequential": True,
                        }
                    ],
                },
                headers=_reviewer_headers(),
            )
            assert bad_resp.status_code == 422

            # Valid 3-step dependent workflow
            good_resp = client.post(
                f"/sessions/{sid}/proposals/multi-step",
                json={
                    "title": "3-Step Audit Workflow",
                    "steps": [
                        {
                            "step_id": "step-1",
                            "name": "Check Primary Task",
                            "tool_name": "mock_task_checker",
                            "inputs": {"task_id": "task-1"},
                            "is_consequential": False,
                        },
                        {
                            "step_id": "step-2",
                            "name": "Generate Audit Report",
                            "tool_name": "mock_report_generator",
                            "inputs": {"title": "Multi-Step Report"},
                            "dependencies": ["step-1"],
                            "is_consequential": True,
                        },
                        {
                            "step_id": "step-3",
                            "name": "Verify Completion",
                            "tool_name": "mock_task_checker",
                            "inputs": {"task_id": "task-2"},
                            "dependencies": ["step-2"],
                            "is_consequential": False,
                        },
                    ],
                },
                headers=_reviewer_headers(),
            )
            assert good_resp.status_code == 201
            pid = good_resp.json()["proposal_id"]

            # Pending cannot execute
            assert client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}, headers=_reviewer_headers()).status_code == 409

            # Approve & execute
            assert client.post(f"/sessions/{sid}/proposals/{pid}/approve", json={}, headers=_reviewer_headers()).status_code == 200
            exec_resp = client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}, headers=_reviewer_headers())
            assert exec_resp.status_code == 200
            body = exec_resp.json()
            assert body["result"]["final_state"] == "succeeded"
            assert body["result"]["executed_step_ids"] == ["step-1", "step-2", "step-3"]
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store
            session_pipeline.proposal_service.executor.checkpoint_store = orig_ckpt

    def test_multi_step_session_failed_step_recovery_idempotency_and_progress(self, tmp_path):
        ckpt_store = CheckpointStore(tmp_path / "rec_ckpts")
        idem_store = IdempotencyStore()
        emitter = ProgressEmitter()
        registry = ToolRegistry()

        step1_calls = {"count": 0}
        step2_should_fail = {"flag": True}
        orig_checker = registry._tools["mock_task_checker"]
        orig_reporter = registry._tools["mock_report_generator"]

        def counting_checker(inputs):
            if inputs.get("task_id") == "task-1":
                step1_calls["count"] += 1
            return orig_checker(inputs)

        def flaky_reporter(inputs):
            if step2_should_fail["flag"]:
                raise RuntimeError("Simulated report failure")
            return orig_reporter(inputs)

        registry._tools["mock_task_checker"] = counting_checker
        registry._tools["mock_report_generator"] = flaky_reporter

        executor = WorkflowExecutor(
            tool_registry=registry,
            checkpoint_store=ckpt_store,
            idempotency_store=idem_store,
            progress_emitter=emitter,
        )
        service = ProposalService(executor=executor, proposal_store=ProposalStore(tmp_path / "rec_props"))
        sessions = InMemorySessionRepository()
        pipeline = SessionWorkflowPipeline(proposal_service=service, sessions=sessions)

        sid = sessions.create().session_id
        proposal = pipeline.create_session_workflow_proposal(
            session_id=sid,
            title="Multi-step Recovery",
            steps=[
                {
                    "step_id": "step-1",
                    "name": "Check Task",
                    "tool_name": "mock_task_checker",
                    "inputs": {"task_id": "task-1"},
                    "is_consequential": False,
                },
                {
                    "step_id": "step-2",
                    "name": "Generate Report",
                    "tool_name": "mock_report_generator",
                    "inputs": {"title": "Recovery Report"},
                    "dependencies": ["step-1"],
                    "is_consequential": True,
                },
                {
                    "step_id": "step-3",
                    "name": "Post-Report Check",
                    "tool_name": "mock_task_checker",
                    "inputs": {"task_id": "task-3"},
                    "dependencies": ["step-2"],
                    "is_consequential": False,
                },
            ],
            granted_scopes=["task:read", "report:write"],
        )
        pipeline.approve_session_proposal(sid, proposal.proposal_id, by="reviewer")

        # Step 2 fails -> Step 3 must remain blocked/skipped
        step2_should_fail["flag"] = True
        failed_exec = pipeline.execute_session_proposal(
            sid, proposal.proposal_id, granted_scopes=["task:read", "report:write"]
        )
        assert failed_exec["result"]["final_state"] == "failed"
        assert step1_calls["count"] == 1
        assert len(_MOCK_GENERATED_REPORTS) == 0

        # Resolve failure & resume from checkpoint
        step2_should_fail["flag"] = False
        resumed = executor.resume(proposal.workflow_id, granted_scopes=["task:read", "report:write"])
        assert resumed.final_state == WorkflowState.SUCCEEDED
        assert resumed.executed_step_ids == ["step-1", "step-2", "step-3"]
        # Step 1 did NOT re-execute (idempotency preserved)
        assert step1_calls["count"] == 1
        assert len(_MOCK_GENERATED_REPORTS) == 1

        # Progress events have no duplicate step_completed for step-1
        events = emitter.get_events(proposal.workflow_id)
        step1_completed = [e for e in events if e.event_type == "step_completed" and e.step_id == "step-1"]
        assert len(step1_completed) == 1
        assert any(e.event_type == "workflow_resumed" for e in events)
        assert any(e.event_type == "step_skipped" and e.step_id == "step-3" for e in events)


# ---------------------------------------------------------------------------
# TASK 4: Protected Session Creation / Transcript, Web UI Auth & ZIP Packaging
# ---------------------------------------------------------------------------

def _basic_headers(username: str, password: str) -> dict:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


class TestSessionEndpointProtectionAndRoles:
    def test_unauthenticated_and_viewer_blocked_from_session_create_and_process_transcript(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "sess_auth_props")
        try:
            client = TestClient(app)

            # Unauthenticated POST /sessions -> 401
            assert client.post("/sessions", json={}).status_code == 401
            assert client.post("/api/v1/sessions", json={}).status_code == 401

            # Viewer POST /sessions -> 403
            assert client.post("/sessions", json={}, headers=_viewer_headers()).status_code == 403

            # Create valid session as reviewer
            sid = client.post("/sessions", json={}, headers=_reviewer_headers()).json()["session_id"]

            # Unauthenticated process-transcript -> 401
            assert client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
            ).status_code == 401

            # Viewer process-transcript -> 403
            assert client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=_viewer_headers(),
            ).status_code == 403
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store

    def test_auth_me_reviewer_admin_and_invalid_credentials(self, tmp_path):
        from src.routes.sessions import session_pipeline

        orig_store = session_pipeline.proposal_service.proposal_store
        session_pipeline.proposal_service.proposal_store = ProposalStore(tmp_path / "auth_me_props")
        try:
            client = TestClient(app)

            # Unauthenticated / invalid credentials -> 401
            assert client.get("/sessions/auth/me").status_code == 401
            assert client.get("/sessions/auth/me", headers=_basic_headers("reviewer", "wrong-pass")).status_code == 401

            # Valid reviewer Basic auth -> 200
            rev_resp = client.get("/sessions/auth/me", headers=_basic_headers("reviewer", "local-reviewer-pass"))
            assert rev_resp.status_code == 200
            assert rev_resp.json()["role"] == "reviewer"

            # Valid admin Basic auth -> 200 and can create/process/approve/execute
            admin_hdr = _basic_headers("admin", "local-admin-pass")
            adm_resp = client.get("/sessions/auth/me", headers=admin_hdr)
            assert adm_resp.status_code == 200
            assert adm_resp.json()["role"] == "admin"

            sid = client.post("/sessions", json={}, headers=admin_hdr).json()["session_id"]
            r = client.post(
                f"/sessions/{sid}/process-transcript",
                json={"transcript": "Move these files into the archive folder"},
                headers=admin_hdr,
            )
            assert r.status_code == 201
            pid = r.json()["proposal"]["proposal_id"]
            assert client.post(f"/sessions/{sid}/proposals/{pid}/approve", json={}, headers=admin_hdr).status_code == 200
            exec_res = client.post(f"/sessions/{sid}/proposals/{pid}/execute", json={}, headers=admin_hdr)
            assert exec_res.status_code == 200
            assert exec_res.json()["result"]["final_state"] == "succeeded"
        finally:
            session_pipeline.proposal_service.proposal_store = orig_store


class TestWebUIAuthAndPackaging:
    def test_web_ui_login_uses_in_memory_auth_only_and_handles_401_403(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        js = (root / "web" / "app.js").read_text(encoding="utf-8")

        for element_id in (
            'id="auth-login-form"',
            'id="auth-username"',
            'id="auth-password"',
            'id="btn-auth-login"',
            'id="btn-auth-logout"',
            'id="auth-status-badge"',
        ):
            assert element_id in html

        # In-memory auth state, logout cleanup, and 401/403 handling
        assert "let inMemoryAuthHeader = null;" in js
        assert "function logoutSessionAuth()" in js
        assert "formatBackendAuthError" in js
        assert "statusCode === 401" in js
        assert "statusCode === 403" in js
        assert "/sessions/auth/me" in js
        assert "headers: getSessionAuthHeaders()" in js

        # Must never persist credentials/headers in browser storage
        assert "localStorage" not in js
        assert "sessionStorage" not in js
        assert "document.cookie" not in js

    def test_clean_dist_zip_excludes_runtime_data_and_preserves_source(self, tmp_path):
        from package_project import build_clean_dist_zip

        root = Path(__file__).resolve().parent.parent
        out_zip = tmp_path / "clean_dist.zip"
        build_clean_dist_zip(root_dir=root, output_zip=out_zip)

        assert out_zip.exists()
        with zipfile.ZipFile(out_zip, "r") as zf:
            names = set(zf.namelist())

        # Must exclude all runtime data and caches
        assert not any(n.startswith("data/") for n in names)
        assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)
        assert not any(n.startswith(".pytest_cache") for n in names)

        # Must include required source, UI, and tests
        assert "agentic_workflow/executor.py" in names
        assert "src/routes/sessions.py" in names
        assert "src/core/auth.py" in names
        assert "web/index.html" in names
        assert "web/app.js" in names
        assert "tests/test_week3_final_review_fixes.py" in names
