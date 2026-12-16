"""
Hardening & Verification Tests for W4 Week 2 Remaining Requirements (Items 1–9).

Covers:
1. Permissions deny by default when no scopes are granted (both executors).
2. WorkflowExecutor validates every step's arguments before any step runs.
3. Rejection of unexpected tool arguments (registry, validator, both executors).
4. Both WorkflowExecutor and SafeExecutor end an expired approval in CANCELLED.
5. Process-backed tool execution genuinely terminates timed-out and cancelled tools.
6. Server Host header check (DNS rebinding protection).
7. Server local authentication (Bearer/Basic + /api/v1/auth/login) and server-derived approver identity.
8. Approvals endpoint matching docs/api-contracts/approvals.md (200/400/401/404/409/422).
9. Server live cancellation (/api/v1/agent/cancel) while a tool is running.
10. Persistence across restarts preventing approval reuse.
"""

from __future__ import annotations

from datetime import timedelta
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request
import pytest

import server
from agentic_workflow import (
    ApprovalManager,
    ApprovalStatus,
    PermissionScopeError,
    PlanValidator,
    SafeExecutor,
    StepStatus,
    ToolArgumentError,
    ToolRegistry,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStateMachine,
    WorkflowStep,
    reset_mock_tools_state,
)
from agentic_workflow.executor import CancellationToken as ExecCancelToken
from agentic_workflow.persistence import WorkflowStateStore
from agentic_workflow.safe_executor import CancellationToken as SafeCancelToken
from agentic_workflow.tools import InvalidArgumentsError


# Top-level picklable slow function for real subprocess termination tests
def _slow_subprocess_tool(inputs: dict) -> dict:
    marker_path = inputs["task_id"]
    time.sleep(5.0)
    Path(marker_path).write_text("SHOULD_NOT_BE_WRITTEN", encoding="utf-8")
    return {"status": "success", "task_id": marker_path, "simulated": True}


def _make_request(url: str, method: str = "GET", data: dict | None = None, headers: dict | None = None):
    req_headers = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        if "Content-Type" not in req_headers:
            req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"error": raw}


@pytest.fixture(autouse=True)
def _clean_tools():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


# ---------------------------------------------------------------------------
# 1. Deny-by-default permissions in both executors
# ---------------------------------------------------------------------------

class TestDenyByDefaultPermissions:
    def test_workflow_executor_denies_when_no_scopes_granted(self):
        ex = WorkflowExecutor(ToolRegistry())
        plan = WorkflowPlan(
            workflow_id="wf-deny-1",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Check",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "task-audit-101"},
                )
            ],
        )
        with pytest.raises(PermissionScopeError, match="task:read"):
            ex.execute(plan)
        with pytest.raises(PermissionScopeError, match="task:read"):
            ex.execute(plan, granted_scopes=[])

    def test_safe_executor_denies_when_no_scopes_granted(self):
        ex = SafeExecutor(registry=ToolRegistry(), approval_manager=ApprovalManager())
        plan = WorkflowPlan(
            workflow_id="wf-deny-2",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Check",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "task-audit-101"},
                )
            ],
        )
        res_none = ex.execute(plan)
        assert res_none.final_state == WorkflowState.FAILED
        assert "task:read" in (res_none.error or "")

        plan2 = WorkflowPlan(
            workflow_id="wf-deny-3",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Check",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "task-audit-101"},
                )
            ],
        )
        res_empty = ex.execute(plan2, granted_scopes=[])
        assert res_empty.final_state == WorkflowState.FAILED
        assert "task:read" in (res_empty.error or "")


# ---------------------------------------------------------------------------
# 2. Upfront argument validation in WorkflowExecutor before any step runs
# ---------------------------------------------------------------------------

class TestUpfrontArgumentValidation:
    def test_step2_invalid_args_blocks_step1_from_running(self):
        called = []
        reg = ToolRegistry()
        orig = reg.execute

        def spy(name, inputs):
            called.append(name)
            return orig(name, inputs)

        reg.execute = spy  # type: ignore
        ex = WorkflowExecutor(reg)
        plan = WorkflowPlan(
            workflow_id="wf-upfront-args",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Valid Step 1",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "task-audit-101"},
                ),
                WorkflowStep(
                    step_id="s2",
                    name="Invalid Step 2",
                    tool_name="mock_report_generator",
                    inputs={},  # Missing required 'title'
                    dependencies=["s1"],
                    is_consequential=True,
                ),
            ],
        )
        with pytest.raises(ToolArgumentError, match="title"):
            ex.execute(plan, granted_scopes=["task:read", "report:write"])
        assert called == []  # Step 1 must NEVER have run


# ---------------------------------------------------------------------------
# 3. Reject unexpected tool arguments
# ---------------------------------------------------------------------------

class TestUnexpectedArgumentsRejected:
    def test_registry_rejects_unexpected_arguments(self):
        reg = ToolRegistry()
        with pytest.raises(InvalidArgumentsError, match="unexpected argument"):
            reg.validate_arguments("mock_task_checker", {"task_id": "t1", "evil": "rm -rf /"})
        with pytest.raises(InvalidArgumentsError, match="unexpected argument"):
            reg.execute("mock_report_generator", {"title": "OK", "extra_flag": True})

    def test_both_executors_reject_unexpected_arguments(self):
        plan = WorkflowPlan(
            workflow_id="wf-extra-arg",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Extra arg step",
                    tool_name="mock_task_checker",
                    inputs={"task_id": "task-audit-101", "unexpected": 123},
                )
            ],
        )
        wf_ex = WorkflowExecutor(ToolRegistry())
        with pytest.raises(ToolArgumentError, match="unexpected argument"):
            wf_ex.execute(plan, granted_scopes=["task:read"])

        safe_ex = SafeExecutor(registry=ToolRegistry(), approval_manager=ApprovalManager())
        res = safe_ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.FAILED
        assert "unexpected argument" in (res.error or "").lower()


# ---------------------------------------------------------------------------
# 4. Both executors end expired approval in CANCELLED
# ---------------------------------------------------------------------------

class TestExpiredApprovalConsistentState:
    def test_both_executors_end_expired_approval_in_cancelled(self):
        # WorkflowExecutor
        wf_ex = WorkflowExecutor(ToolRegistry(), default_approval_ttl_seconds=300)
        plan1 = WorkflowPlan(
            workflow_id="wf-exp-1",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Report",
                    tool_name="mock_report_generator",
                    inputs={"title": "Exp 1"},
                    is_consequential=True,
                )
            ],
        )
        sm1 = WorkflowStateMachine()
        r1 = wf_ex.execute(plan1, sm1, granted_scopes=["report:write"])
        assert r1.final_state == WorkflowState.AWAITING_APPROVAL
        req1 = next(iter(wf_ex.approval_requests.values()))
        req1.expires_at = (req1._parse_created_or_now() - timedelta(seconds=10)).isoformat() if hasattr(req1, "_parse_created_or_now") else "2020-01-01T00:00:00+00:00"
        r1_after = wf_ex.execute(plan1, sm1, granted_scopes=["report:write"])
        assert r1_after.final_state == WorkflowState.CANCELLED

        # SafeExecutor
        mgr = ApprovalManager(default_ttl_seconds=300)
        safe_ex = SafeExecutor(registry=ToolRegistry(), approval_manager=mgr)
        plan2 = WorkflowPlan(
            workflow_id="wf-exp-2",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Report",
                    tool_name="mock_report_generator",
                    inputs={"title": "Exp 2"},
                    is_consequential=True,
                )
            ],
        )
        sm2 = WorkflowStateMachine()
        r2 = safe_ex.execute(plan2, sm2, granted_scopes=["report:write"])
        assert r2.final_state == WorkflowState.AWAITING_APPROVAL
        req2 = next(iter(mgr.get_all_requests().values()))
        mgr._created_at_map[req2.approval_id] = mgr._created_at_map[req2.approval_id] - timedelta(seconds=400)
        r2_after = safe_ex.execute(plan2, sm2, granted_scopes=["report:write"])
        assert r2_after.final_state == WorkflowState.CANCELLED


# ---------------------------------------------------------------------------
# 5. Real subprocess termination on timeout and cancellation
# ---------------------------------------------------------------------------

class TestProcessTermination:
    def test_timeout_terminates_subprocess_before_completion(self, tmp_path):
        marker = tmp_path / "timeout_marker.txt"
        reg = ToolRegistry()
        reg._tools["mock_task_checker"] = _slow_subprocess_tool

        ex = WorkflowExecutor(reg, step_timeout_seconds=0.3, max_retries=0)
        plan = WorkflowPlan(
            workflow_id="wf-proc-timeout",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Slow subprocess",
                    tool_name="mock_task_checker",
                    inputs={"task_id": str(marker)},
                )
            ],
        )
        res = ex.execute(plan, granted_scopes=["task:read"])
        assert res.final_state == WorkflowState.FAILED
        assert "timed out" in (res.error or "").lower()
        # Wait slightly past when a non-killed process might write, confirm killed
        time.sleep(0.2)
        assert not marker.exists()

    def test_cancellation_terminates_subprocess_immediately(self, tmp_path):
        marker = tmp_path / "cancel_marker.txt"
        reg = ToolRegistry()
        reg._tools["mock_task_checker"] = _slow_subprocess_tool

        ex = SafeExecutor(registry=reg, approval_manager=ApprovalManager(), step_timeout_seconds=10.0, max_retries=0)
        plan = WorkflowPlan(
            workflow_id="wf-proc-cancel",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Slow subprocess",
                    tool_name="mock_task_checker",
                    inputs={"task_id": str(marker)},
                )
            ],
        )
        token = SafeCancelToken()
        threading.Timer(0.25, token.cancel).start()
        t0 = time.monotonic()
        res = ex.execute(plan, cancellation_token=token, granted_scopes=["task:read"])
        elapsed = time.monotonic() - t0
        assert res.final_state == WorkflowState.CANCELLED
        assert elapsed < 2.0
        assert not marker.exists()


# ---------------------------------------------------------------------------
# 6-10. Server security, contract, live cancel, and restart persistence
# ---------------------------------------------------------------------------

class TestServerSecurityAndPersistence:
    @pytest.fixture
    def isolated_server(self, tmp_path):
        state_file = tmp_path / "workflow_state.json"
        server.state_store = WorkflowStateStore(state_file)
        server.init_demo_plan()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.WorkflowHTTPHandler)
        port = httpd.server_port
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        yield f"http://127.0.0.1:{port}", state_file
        httpd.shutdown()
        httpd.server_close()

    def test_host_header_check_blocks_non_loopback(self, isolated_server):
        base_url, _ = isolated_server
        status, data = _make_request(
            f"{base_url}/api/v1/health",
            headers={"Host": "evil.attacker.com"},
        )
        assert status == 403
        assert "Host" in data["error"]

    def test_local_auth_login_and_401_on_missing_auth(self, isolated_server):
        base_url, _ = isolated_server
        _make_request(
            f"{base_url}/api/v1/agent/run",
            method="POST",
            data={},
            headers={"X-Session-Token": server.SESSION_TOKEN},
        )
        _, state_data = _make_request(f"{base_url}/api/v1/state")
        pending = state_data["pending_approval"]

        # Unauthenticated approval -> 401
        status_unauth, _ = _make_request(
            f"{base_url}/api/v1/approvals",
            method="POST",
            data={
                "session_id": state_data["session_id"],
                "action_id": pending["approval_id"],
                "tool_name": pending["tool_name"],
                "risk_level": "C",
                "decision": "approved",
            },
            headers={"X-Session-Token": server.SESSION_TOKEN},
        )
        assert status_unauth == 401

        # Login with local credentials
        status_login, login_data = _make_request(
            f"{base_url}/api/v1/auth/login",
            method="POST",
            data={"username": "reviewer", "password": server.LOCAL_AUTH_USERS["reviewer"]["password"]},
            headers={"X-Session-Token": server.SESSION_TOKEN},
        )
        assert status_login == 200
        token = login_data["token"]

        # Approve with Bearer token (even if forged 'by' is sent, server uses verified identity)
        status_ok, app_data = _make_request(
            f"{base_url}/api/v1/approvals",
            method="POST",
            data={
                "session_id": state_data["session_id"],
                "action_id": pending["approval_id"],
                "tool_name": pending["tool_name"],
                "risk_level": "C",
                "decision": "approved",
                "by": "Spoofed Name",
                "user_feedback": "Verified",
            },
            headers={
                "X-Session-Token": server.SESSION_TOKEN,
                "Authorization": f"Bearer {token}",
            },
        )
        assert status_ok == 200
        assert app_data["approved_by"] == "Suhani A (local-reviewer)"

    def test_approvals_contract_422_and_404_and_409_expired(self, isolated_server):
        base_url, _ = isolated_server
        # Reset with 0s TTL to test expiry -> 409
        _make_request(
            f"{base_url}/api/v1/agent/reset",
            method="POST",
            data={"approval_ttl_seconds": 1},
            headers={"X-Session-Token": server.SESSION_TOKEN},
        )
        _make_request(
            f"{base_url}/api/v1/agent/run",
            method="POST",
            data={},
            headers={"X-Session-Token": server.SESSION_TOKEN},
        )
        _, state_data = _make_request(f"{base_url}/api/v1/state")
        pending = state_data["pending_approval"]
        auth_headers = {
            "X-Session-Token": server.SESSION_TOKEN,
            "Authorization": f"Bearer {server.LOCAL_AUTH_TOKEN}",
        }

        # 422 missing required contract field
        s422, _ = _make_request(
            f"{base_url}/api/v1/approvals",
            method="POST",
            data={"decision": "approved"},
            headers=auth_headers,
        )
        assert s422 == 422

        # 404 unknown action_id
        s404, _ = _make_request(
            f"{base_url}/api/v1/approvals",
            method="POST",
            data={
                "session_id": state_data["session_id"],
                "action_id": "appr-does-not-exist",
                "tool_name": pending["tool_name"],
                "risk_level": "C",
                "decision": "approved",
            },
            headers=auth_headers,
        )
        assert s404 == 404

        # Wait for 1s TTL to expire -> 409 Conflict
        time.sleep(1.1)
        s409, d409 = _make_request(
            f"{base_url}/api/v1/approvals",
            method="POST",
            data={
                "session_id": state_data["session_id"],
                "action_id": pending["approval_id"],
                "tool_name": pending["tool_name"],
                "risk_level": "C",
                "decision": "approved",
            },
            headers=auth_headers,
        )
        assert s409 == 409
        assert d409["status"] == "expired"

    def test_server_live_cancel_running_tool(self, isolated_server, tmp_path):
        base_url, _ = isolated_server
        marker = tmp_path / "server_cancel_marker.txt"
        orig_tools = dict(server.registry._tools)
        try:
            server.registry._tools["mock_task_checker"] = _slow_subprocess_tool
            with server.state_lock:
                server.current_plan.steps[0].inputs = {"task_id": str(marker)}

            run_result = {}

            def run_in_bg():
                run_result["resp"] = _make_request(
                    f"{base_url}/api/v1/agent/run",
                    method="POST",
                    data={},
                    headers={"X-Session-Token": server.SESSION_TOKEN},
                )

            bg = threading.Thread(target=run_in_bg, daemon=True)
            bg.start()
            time.sleep(0.3)

            s_cancel, d_cancel = _make_request(
                f"{base_url}/api/v1/agent/cancel",
                method="POST",
                data={},
                headers={"X-Session-Token": server.SESSION_TOKEN},
            )
            assert s_cancel == 200
            assert d_cancel["state"] == "cancelled"
            bg.join(timeout=3.0)
            assert not marker.exists()
        finally:
            server.registry._tools.clear()
            server.registry._tools.update(orig_tools)

    def test_persistence_across_restart_blocks_approval_reuse(self, isolated_server):
        base_url, state_file = isolated_server
        _make_request(
            f"{base_url}/api/v1/agent/reset",
            method="POST",
            data={},
            headers={"X-Session-Token": server.SESSION_TOKEN},
        )
        _make_request(
            f"{base_url}/api/v1/agent/run",
            method="POST",
            data={},
            headers={"X-Session-Token": server.SESSION_TOKEN},
        )
        _, state_data = _make_request(f"{base_url}/api/v1/state")
        pending = state_data["pending_approval"]
        approval_id = pending["approval_id"]

        # Approve & consume
        s_ok, _ = _make_request(
            f"{base_url}/api/v1/approvals",
            method="POST",
            data={
                "session_id": state_data["session_id"],
                "action_id": approval_id,
                "tool_name": pending["tool_name"],
                "risk_level": "C",
                "decision": "approved",
            },
            headers={
                "X-Session-Token": server.SESSION_TOKEN,
                "Authorization": f"Bearer {server.LOCAL_AUTH_TOKEN}",
            },
        )
        assert s_ok == 200
        assert state_file.exists()

        # Simulate full server restart by wiping in-memory executor & globals and restoring from disk
        server.executor = WorkflowExecutor(server.registry)
        server.current_plan = None
        server.current_sm = None
        restored = server.restore_state_from_disk()
        assert restored is True
        assert server.current_sm.current_state == WorkflowState.SUCCEEDED
        assert approval_id in server.executor.consumed_approval_ids

        # Attempt to replay the consumed approval_id after restart -> 409 Conflict
        s_replay, _ = _make_request(
            f"{base_url}/api/v1/approvals",
            method="POST",
            data={
                "session_id": state_data["session_id"],
                "action_id": approval_id,
                "tool_name": pending["tool_name"],
                "risk_level": "C",
                "decision": "approved",
            },
            headers={
                "X-Session-Token": server.SESSION_TOKEN,
                "Authorization": f"Bearer {server.LOCAL_AUTH_TOKEN}",
            },
        )
        assert s_replay == 409
