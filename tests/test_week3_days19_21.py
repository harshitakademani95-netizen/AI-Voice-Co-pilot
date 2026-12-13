"""
Week 3 Days 19–21 Tests: Reasoning Proposals, Backend Approval State,
API Integration, UI Integration, Security, and Regression.

All tests run in mock mode only with harmless mock tools.
No arbitrary sleep-based timing.
"""

from __future__ import annotations

from datetime import timedelta
from http.server import ThreadingHTTPServer
import json
import threading
import urllib.error
import urllib.request
import pytest

import server
from agentic_workflow import (
    ApprovalExpiredError,
    ApprovalStatus,
    InvalidPlanError,
    PermissionScopeError,
    ProposalModificationError,
    ProposalNotFoundError,
    ProposalService,
    ProposalStatus,
    ProposalStore,
    ToolArgumentError,
    ToolRegistry,
    UnknownToolError,
    WorkflowExecutor,
    WorkflowState,
    reset_mock_tools_state,
)
from agentic_workflow.approval_policy import (
    ApprovalAlreadyResolvedError,
    ExecutionBlockedError,
)
from agentic_workflow.tools import _MOCK_GENERATED_REPORTS


@pytest.fixture(autouse=True)
def _clean_tools():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


@pytest.fixture
def service(tmp_path):
    ex = WorkflowExecutor(tool_registry=ToolRegistry())
    store = ProposalStore(tmp_path / "proposals")
    return ProposalService(executor=ex, proposal_store=store)


def _valid_steps():
    return [
        {
            "step_id": "s1",
            "name": "Check Task",
            "tool_name": "mock_task_checker",
            "inputs": {"task_id": "task-audit-101"},
            "expected_output": "Task status",
        },
        {
            "step_id": "s2",
            "name": "Generate Report",
            "tool_name": "mock_report_generator",
            "inputs": {"title": "Proposal Test Report"},
            "dependencies": ["s1"],
            "is_consequential": True,
            "expected_output": "Mock report ID",
        },
    ]


# ---------------------------------------------------------------------------
# 1. Day 19: Reasoning Proposal Validation & Non-Execution
# ---------------------------------------------------------------------------

class TestReasoningProposals:
    def test_valid_proposal_created_and_does_not_execute_tools(self, service):
        calls = [0]
        orig = service.registry._tools["mock_task_checker"]
        service.registry._tools["mock_task_checker"] = lambda inp: (calls.__setitem__(0, calls[0] + 1) or orig(inp))

        prop = service.create_proposal(
            workflow_id="wf-prop-1",
            title="Valid Proposal",
            steps=_valid_steps(),
            granted_scopes=["task:read", "report:write"],
        )
        assert prop.proposal_id.startswith("prop-")
        assert prop.validation_passed is True
        assert prop.status == ProposalStatus.PENDING
        assert prop.approval_status == ApprovalStatus.PENDING
        assert prop.required_tools == ["mock_task_checker", "mock_report_generator"]
        assert set(prop.required_scopes) == {"task:read", "report:write"}
        assert prop.plan_hash
        assert calls[0] == 0
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_invalid_tool_rejected(self, service):
        with pytest.raises(UnknownToolError):
            service.create_proposal(
                workflow_id="wf-bad-tool",
                steps=[{"step_id": "s1", "name": "Bad", "tool_name": "rm_rf", "inputs": {}}],
                granted_scopes=["task:read"],
            )

    def test_invalid_arguments_rejected(self, service):
        with pytest.raises(ToolArgumentError):
            service.create_proposal(
                workflow_id="wf-bad-args",
                steps=[{"step_id": "s1", "name": "Missing", "tool_name": "mock_task_checker", "inputs": {}}],
                granted_scopes=["task:read"],
            )

    def test_unknown_dependency_rejected(self, service):
        with pytest.raises(InvalidPlanError, match="unknown dependency"):
            service.create_proposal(
                workflow_id="wf-bad-dep",
                steps=[{
                    "step_id": "s1",
                    "name": "Check",
                    "tool_name": "mock_task_checker",
                    "inputs": {"task_id": "t1"},
                    "dependencies": ["ghost"],
                }],
                granted_scopes=["task:read"],
            )

    def test_circular_dependency_rejected(self, service):
        with pytest.raises(InvalidPlanError, match="Cyclic dependency"):
            service.create_proposal(
                workflow_id="wf-cycle",
                steps=[
                    {
                        "step_id": "s1",
                        "name": "One",
                        "tool_name": "mock_task_checker",
                        "inputs": {"task_id": "t1"},
                        "dependencies": ["s2"],
                    },
                    {
                        "step_id": "s2",
                        "name": "Two",
                        "tool_name": "mock_task_checker",
                        "inputs": {"task_id": "t2"},
                        "dependencies": ["s1"],
                    },
                ],
                granted_scopes=["task:read"],
            )

    def test_unauthorized_scope_rejected(self, service):
        with pytest.raises(PermissionScopeError):
            service.create_proposal(
                workflow_id="wf-no-scope",
                steps=_valid_steps(),
                granted_scopes=["task:read"],  # missing report:write
            )


# ---------------------------------------------------------------------------
# 2. Day 20: Approval Lifecycle & Security Hardening
# ---------------------------------------------------------------------------

class TestProposalApprovalLifecycle:
    def test_pending_proposal_cannot_execute(self, service):
        prop = service.create_proposal(
            workflow_id="wf-pending",
            steps=_valid_steps(),
            granted_scopes=["task:read", "report:write"],
        )
        with pytest.raises(ExecutionBlockedError, match="pending"):
            service.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_approved_proposal_executes_and_consumes_approval(self, service):
        prop = service.create_proposal(
            workflow_id="wf-approve",
            steps=_valid_steps(),
            granted_scopes=["task:read", "report:write"],
        )
        service.approve_proposal(prop.proposal_id, by="Reviewer A", comment="OK")
        res = service.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert res.final_state == WorkflowState.SUCCEEDED
        assert res.executed_step_ids == ["s1", "s2"]
        assert len(_MOCK_GENERATED_REPORTS) == 1

        # Cannot replay consumed approval
        with pytest.raises(ExecutionBlockedError, match="consumed"):
            service.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])

    def test_rejected_proposal_cannot_execute(self, service):
        prop = service.create_proposal(
            workflow_id="wf-reject",
            steps=_valid_steps(),
            granted_scopes=["task:read", "report:write"],
        )
        service.reject_proposal(prop.proposal_id, by="Reviewer A", comment="No")
        with pytest.raises(ExecutionBlockedError, match="rejected"):
            service.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_expired_approval_cannot_execute_deterministic(self, service):
        prop = service.create_proposal(
            workflow_id="wf-expire",
            steps=_valid_steps(),
            granted_scopes=["task:read", "report:write"],
            ttl_seconds=60,
        )
        # Deterministically backdate creation time (no sleep)
        service.approval_manager._created_at_map[prop.approval_id] -= timedelta(seconds=120)

        with pytest.raises(ApprovalExpiredError):
            service.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0
        status = service.get_approval_status(prop.proposal_id)
        assert status["approval_status"] == "expired"

    def test_duplicate_approval_rejected(self, service):
        prop = service.create_proposal(
            workflow_id="wf-dup-appr",
            steps=_valid_steps(),
            granted_scopes=["task:read", "report:write"],
        )
        service.approve_proposal(prop.proposal_id, by="Reviewer A")
        with pytest.raises(ApprovalAlreadyResolvedError):
            service.approve_proposal(prop.proposal_id, by="Reviewer B")

    def test_cross_proposal_approval_reuse_blocked(self, service):
        p1 = service.create_proposal("wf-p1", _valid_steps(), granted_scopes=["task:read", "report:write"])
        p2 = service.create_proposal("wf-p2", _valid_steps(), granted_scopes=["task:read", "report:write"])
        service.approve_proposal(p1.proposal_id, by="Reviewer A")

        # Tamper p2's approval_id to point to p1's approved request
        p2.approval_id = p1.approval_id
        service.proposal_store.save(p2)

        with pytest.raises(ExecutionBlockedError, match="bound to workflow"):
            service.execute_proposal(p2.proposal_id, granted_scopes=["task:read", "report:write"])

    def test_modified_proposal_cannot_reuse_earlier_approval(self, service):
        prop = service.create_proposal(
            workflow_id="wf-tamper",
            steps=_valid_steps(),
            granted_scopes=["task:read", "report:write"],
        )
        service.approve_proposal(prop.proposal_id, by="Reviewer A")

        # Modify step inputs after approval and persist
        loaded = service.proposal_store.load(prop.proposal_id)
        assert loaded is not None
        loaded.steps[1].inputs["title"] = "Tampered Title"
        service.proposal_store.save(loaded)

        with pytest.raises(ProposalModificationError, match="modified after approval"):
            service.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_unknown_proposal_raises_not_found(self, service):
        with pytest.raises(ProposalNotFoundError):
            service.get_proposal("prop-nonexistent")


# ---------------------------------------------------------------------------
# 3. Day 20–21: Backend API & UI Integration Tests
# ---------------------------------------------------------------------------

def _http(url: str, method: str = "GET", data: dict | None = None, headers: dict | None = None):
    req_headers = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            raw = resp.read().decode("utf-8")
            ct = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(raw) if "application/json" in ct else raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"error": raw}


@pytest.fixture(scope="module")
def proposal_server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("w3_server")
    orig_store = server.proposal_store
    orig_service = server.proposal_service
    server.proposal_store = ProposalStore(tmp / "proposals")
    server.proposal_service = ProposalService(executor=server.executor, proposal_store=server.proposal_store)
    server.init_demo_plan()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.WorkflowHTTPHandler)
    port = httpd.server_port
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    httpd.server_close()
    server.proposal_store = orig_store
    server.proposal_service = orig_service


class TestProposalAPIAndUI:
    def _auth_headers(self):
        return {
            "Content-Type": "application/json",
            "X-Session-Token": server.SESSION_TOKEN,
            "Authorization": f"Bearer {server.LOCAL_AUTH_TOKEN}",
        }

    def _csrf_headers(self):
        return {
            "Content-Type": "application/json",
            "X-Session-Token": server.SESSION_TOKEN,
        }

    def test_proposal_api_end_to_end_approved_and_rejected(self, proposal_server):
        # 0. Unauthenticated proposal creation -> 401
        st, _ = _http(
            f"{proposal_server}/api/v1/proposals",
            method="POST",
            data={"workflow_id": "wf-api-unauth", "title": "Unauth", "steps": _valid_steps()},
            headers=self._csrf_headers(),
        )
        assert st == 401

        # 1. Create proposal (authenticated)
        st, prop = _http(
            f"{proposal_server}/api/v1/proposals",
            method="POST",
            data={"workflow_id": "wf-api-1", "title": "API Proposal", "steps": _valid_steps()},
            headers=self._auth_headers(),
        )
        assert st == 201
        pid = prop["proposal_id"]

        # 2. List & Get
        st, listed = _http(f"{proposal_server}/api/v1/proposals")
        assert st == 200
        assert any(p["proposal_id"] == pid for p in listed["proposals"])

        st, fetched = _http(f"{proposal_server}/api/v1/proposals/{pid}")
        assert st == 200
        assert fetched["proposal_id"] == pid

        # 3. Execute while pending -> 409 blocked
        st, blocked = _http(
            f"{proposal_server}/api/v1/proposals/{pid}/execute",
            method="POST",
            data={},
            headers=self._auth_headers(),
        )
        assert st == 409

        # 4. Approve without auth -> 401
        st, unauth = _http(
            f"{proposal_server}/api/v1/proposals/{pid}/approve",
            method="POST",
            data={},
            headers=self._csrf_headers(),
        )
        assert st == 401

        # 5. Approve with auth -> 200
        st, approved = _http(
            f"{proposal_server}/api/v1/proposals/{pid}/approve",
            method="POST",
            data={"comment": "LGTM"},
            headers=self._auth_headers(),
        )
        assert st == 200
        assert approved["approval_status"] == "approved"

        # 6. Check approval status endpoint
        st, appr_status = _http(f"{proposal_server}/api/v1/proposals/{pid}/approval")
        assert st == 200
        assert appr_status["approval_status"] == "approved"

        # 7. Execute approved -> 200 SUCCEEDED
        st, executed = _http(
            f"{proposal_server}/api/v1/proposals/{pid}/execute",
            method="POST",
            data={},
            headers=self._auth_headers(),
        )
        assert st == 200
        assert executed["result"]["final_state"] == "succeeded"

        # 8. Second proposal: reject -> execute blocked (409)
        st, p2 = _http(
            f"{proposal_server}/api/v1/proposals",
            method="POST",
            data={"workflow_id": "wf-api-2", "steps": _valid_steps()},
            headers=self._auth_headers(),
        )
        assert st == 201
        pid2 = p2["proposal_id"]
        st, _ = _http(
            f"{proposal_server}/api/v1/proposals/{pid2}/reject",
            method="POST",
            data={"comment": "Rejected"},
            headers=self._auth_headers(),
        )
        assert st == 200
        st, _ = _http(
            f"{proposal_server}/api/v1/proposals/{pid2}/execute",
            method="POST",
            data={},
            headers=self._auth_headers(),
        )
        assert st == 409

    def test_invalid_proposal_ids_and_malformed_requests(self, proposal_server):
        st, _ = _http(f"{proposal_server}/api/v1/proposals/prop-does-not-exist")
        assert st == 404

        st, _ = _http(
            f"{proposal_server}/api/v1/proposals",
            method="POST",
            data={"workflow_id": "", "steps": []},
            headers=self._auth_headers(),
        )
        assert st == 422

    def test_ui_renders_proposals_and_approval_controls(self, proposal_server):
        st, html = _http(f"{proposal_server}/")
        assert st == 200
        assert isinstance(html, str)
        assert 'id="proposals-panel"' in html
        assert 'id="proposals-list"' in html
        assert 'id="proposal-detail"' in html
        assert "createSampleProposal()" in html
        assert "approveProposal(" in html
        assert "rejectProposal(" in html
        assert "executeProposal(" in html
        assert "/api/v1/proposals" in html
        assert "confirm(" in html


# ---------------------------------------------------------------------------
# 4. Restart Persistence Regression Tests
# ---------------------------------------------------------------------------

class TestProposalRestartPersistence:
    def _new_service(self, proposal_dir):
        ex = WorkflowExecutor(tool_registry=ToolRegistry())
        return ProposalService(executor=ex, proposal_store=ProposalStore(proposal_dir))

    def test_approved_proposal_remains_executable_after_restart(self, tmp_path):
        prop_dir = tmp_path / "proposals"
        svc1 = self._new_service(prop_dir)
        prop = svc1.create_proposal("wf-restart-ok", _valid_steps(), granted_scopes=["task:read", "report:write"])
        svc1.approve_proposal(prop.proposal_id, by="Reviewer A", comment="Approved before restart")

        # Simulate server restart with fresh executor, approval_manager, and ProposalService
        svc2 = self._new_service(prop_dir)
        res = svc2.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert res.final_state == WorkflowState.SUCCEEDED
        assert len(_MOCK_GENERATED_REPORTS) == 1

        # Simulate another restart: consumed approval cannot be replayed
        svc3 = self._new_service(prop_dir)
        with pytest.raises(ExecutionBlockedError, match="consumed"):
            svc3.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])

    def test_rejected_proposal_remains_blocked_after_restart(self, tmp_path):
        prop_dir = tmp_path / "proposals"
        svc1 = self._new_service(prop_dir)
        prop = svc1.create_proposal("wf-restart-rej", _valid_steps(), granted_scopes=["task:read", "report:write"])
        svc1.reject_proposal(prop.proposal_id, by="Reviewer A", comment="Denied")

        svc2 = self._new_service(prop_dir)
        with pytest.raises(ExecutionBlockedError, match="rejected"):
            svc2.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_expired_approval_remains_blocked_after_restart(self, tmp_path):
        prop_dir = tmp_path / "proposals"
        svc1 = self._new_service(prop_dir)
        prop = svc1.create_proposal(
            "wf-restart-exp",
            _valid_steps(),
            granted_scopes=["task:read", "report:write"],
            ttl_seconds=60,
        )
        # Deterministically backdate persisted approval timestamps before restart
        req = svc1.approval_manager.get_request(prop.approval_id)
        assert req is not None
        from datetime import datetime, timezone
        past = datetime.now(timezone.utc) - timedelta(seconds=120)
        req.created_at = (past - timedelta(seconds=60)).isoformat()
        req.expires_at = past.isoformat()
        svc1.proposal_store.save_approval(req)

        svc2 = self._new_service(prop_dir)
        with pytest.raises(ApprovalExpiredError):
            svc2.execute_proposal(prop.proposal_id, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0

    def test_cross_proposal_binding_enforced_after_restart(self, tmp_path):
        prop_dir = tmp_path / "proposals"
        svc1 = self._new_service(prop_dir)
        p1 = svc1.create_proposal("wf-bind-1", _valid_steps(), granted_scopes=["task:read", "report:write"])
        p2 = svc1.create_proposal("wf-bind-2", _valid_steps(), granted_scopes=["task:read", "report:write"])
        svc1.approve_proposal(p1.proposal_id, by="Reviewer A")

        p2.approval_id = p1.approval_id
        svc1.proposal_store.save(p2)

        svc2 = self._new_service(prop_dir)
        with pytest.raises(ExecutionBlockedError, match="bound to workflow"):
            svc2.execute_proposal(p2.proposal_id, granted_scopes=["task:read", "report:write"])
        assert len(_MOCK_GENERATED_REPORTS) == 0
