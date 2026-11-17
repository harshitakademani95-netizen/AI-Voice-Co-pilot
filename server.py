"""
Local Interactive Web Server for Agentic Workflow Engine (W4).

Provides:
- Web dashboard bound securely to 127.0.0.1
- State Machine visualizer displaying all seven states
- CSRF-protective session token validation
- Safe approval handling with strict decision validation and error handling
- Demonstrable paused and failed execution scenarios
- Real audit events with timestamps sourced from executor state
"""

from datetime import datetime, timezone
import json
from http.server import HTTPServer, BaseHTTPRequestHandler
import secrets
import sys
from typing import Any, Dict, Optional

from agentic_workflow import (
    ApprovalRequest,
    ApprovalStatus,
    InvalidStateTransitionError,
    RiskLevel,
    StepStatus,
    ToolRegistry,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowStateMachine,
    WorkflowStep,
    WorkflowState,
    reset_mock_tools_state,
)

SERVER_PORT = 8000
BIND_HOST = "127.0.0.1"

# Generate a per-session random token for CSRF protection
SESSION_TOKEN = secrets.token_hex(16)

registry = ToolRegistry()
executor = WorkflowExecutor(registry)
current_plan: Optional[WorkflowPlan] = None
current_sm: Optional[WorkflowStateMachine] = None
execution_logs: List[str] = []


def log_event(message: str) -> None:
    now = datetime.now(timezone.utc).strftime("%H:%M:%S")
    execution_logs.append(f"[{now}] {message}")


def init_demo_plan() -> WorkflowPlan:
    global current_plan, current_sm
    reset_mock_tools_state()
    # CRITICAL FIX 1: Clear executor approvals state on plan reset
    executor.reset()

    step1 = WorkflowStep(
        step_id="step-001",
        name="Inspect Codebase Audit Task",
        tool_name="mock_task_checker",
        inputs={"task_id": "task-audit-101"},
        is_consequential=False,
    )
    step2 = WorkflowStep(
        step_id="step-002",
        name="Generate Executive Audit Report",
        tool_name="mock_report_generator",
        inputs={
            "title": "Quarterly Codebase Audit Report",
            "sample_data": {"items_analyzed": 142}
        },
        dependencies=["step-001"],
        is_consequential=True,
    )
    current_plan = WorkflowPlan(
        workflow_id="plan-web-001",
        description="Standard two-step workflow with safety gate.",
        steps=[step1, step2],
    )
    current_sm = WorkflowStateMachine(initial_state=current_plan.state)
    execution_logs.clear()
    log_event("Workflow initialized in DRAFT state (Run ID: " + current_plan.run_id + ").")
    return current_plan


def init_failing_plan() -> WorkflowPlan:
    global current_plan, current_sm
    reset_mock_tools_state()
    executor.reset()

    step1 = WorkflowStep(
        step_id="step-fail-001",
        name="Run Failing Tool Call",
        tool_name="mock_task_checker",
        inputs={},  # Missing required 'task_id' parameter causes ToolExecutionError
        is_consequential=False,
    )
    current_plan = WorkflowPlan(
        workflow_id="plan-fail-scenario",
        description="Failing demonstration scenario to showcase FAILED state.",
        steps=[step1],
    )
    current_sm = WorkflowStateMachine(initial_state=current_plan.state)
    execution_logs.clear()
    log_event("Failing workflow scenario initialized in DRAFT state.")
    return current_plan


HTML_PAGE = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Agentic Workflow Engine — SDE 3 Co-Pilot</title>
  <style>
    :root {{
      --bg: #0f172a;
      --card-bg: #1e293b;
      --accent: #38bdf8;
      --accent-hover: #0284c7;
      --success: #22c55e;
      --warning: #f59e0b;
      --danger: #ef4444;
      --paused: #818cf8;
      --text: #f8fafc;
      --text-muted: #94a3b8;
      --border: #334155;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }}
    body {{ background-color: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }}
    .container {{ max-width: 1050px; margin: 0 auto; }}
    header {{ display: flex; justify-content: space-between; align-items: center; padding-bottom: 20px; border-bottom: 1px solid var(--border); margin-bottom: 24px; }}
    .title-group h1 {{ font-size: 22px; font-weight: 700; color: #fff; }}
    .title-group p {{ font-size: 13px; color: var(--text-muted); margin-top: 4px; }}
    .badge {{ padding: 4px 10px; border-radius: 9999px; font-size: 12px; font-weight: 600; text-transform: uppercase; }}
    .badge-draft {{ background: #334155; color: #cbd5e1; }}
    .badge-running {{ background: #0369a1; color: #bae6fd; }}
    .badge-paused {{ background: #4338ca; color: #e0e7ff; }}
    .badge-awaiting_approval {{ background: #b45309; color: #fef3c7; animation: pulse 2s infinite; }}
    .badge-succeeded {{ background: #15803d; color: #bbf7d0; }}
    .badge-cancelled {{ background: #475569; color: #cbd5e1; }}
    .badge-failed {{ background: #b91c1c; color: #fecaca; }}
    @keyframes pulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.7; }} }}
    
    .grid {{ display: grid; grid-template-columns: 2fr 1fr; gap: 20px; margin-bottom: 24px; }}
    .card {{ background: var(--card-bg); border: 1px solid var(--border); border-radius: 10px; padding: 20px; }}
    .card h2 {{ font-size: 16px; margin-bottom: 14px; display: flex; align-items: center; justify-content: space-between; }}
    
    .state-flow {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; padding: 12px; background: #0f172a; border-radius: 8px; }}
    .state-node {{ padding: 6px 12px; border-radius: 6px; font-size: 12px; font-weight: 600; background: #1e293b; color: #64748b; border: 1px solid var(--border); transition: all 0.2s ease; }}
    .state-node.active {{ background: var(--accent); color: #0f172a; border-color: var(--accent); font-weight: 700; box-shadow: 0 0 10px rgba(56, 189, 248, 0.4); }}
    
    .step-item {{ background: #0f172a; border: 1px solid var(--border); border-radius: 8px; padding: 14px; margin-bottom: 12px; }}
    .step-header {{ display: flex; justify-content: space-between; margin-bottom: 6px; }}
    .step-name {{ font-weight: 600; font-size: 14px; }}
    .step-meta {{ font-size: 12px; color: var(--text-muted); }}
    .step-output {{ background: #1e293b; padding: 8px 12px; border-radius: 4px; font-family: monospace; font-size: 12px; margin-top: 8px; color: #38bdf8; overflow-x: auto; }}
    
    .btn {{ cursor: pointer; border: none; padding: 8px 14px; border-radius: 6px; font-weight: 600; font-size: 13px; transition: 0.15s ease; }}
    .btn-primary {{ background: var(--accent); color: #0f172a; }}
    .btn-primary:hover {{ background: var(--accent-hover); }}
    .btn-success {{ background: var(--success); color: #0f172a; }}
    .btn-danger {{ background: var(--danger); color: #fff; }}
    .btn-warning {{ background: var(--warning); color: #0f172a; }}
    .btn-outline {{ background: transparent; border: 1px solid var(--border); color: var(--text); }}
    .btn-outline:hover {{ background: #334155; }}
    
    .approval-banner {{ background: #451a03; border: 1px solid #b45309; border-radius: 8px; padding: 16px; margin: 16px 0; }}
    .approval-banner h3 {{ color: #fde68a; font-size: 14px; margin-bottom: 6px; }}
    .approval-banner p {{ font-size: 13px; color: #fed7aa; margin-bottom: 12px; }}
    .approval-actions {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
    .input-field {{ background: #1e293b; border: 1px solid var(--border); color: #fff; padding: 6px 10px; border-radius: 4px; font-size: 13px; }}
    
    .tool-tag {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; margin-right: 6px; }}
    .tag-safe {{ background: #064e3b; color: #6ee7b7; }}
    .tag-consequential {{ background: #7c2d12; color: #fdba74; }}
    
    .logs-box {{ background: #0f172a; border-radius: 8px; padding: 12px; font-family: monospace; font-size: 12px; height: 260px; overflow-y: auto; color: #94a3b8; }}
    .logs-box p {{ margin-bottom: 4px; }}
    .logs-box span.ts {{ color: #64748b; margin-right: 8px; }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="title-group">
        <h1>AI Voice Co-Pilot — Agentic Workflow Engine (W4)</h1>
        <p>Foundation: Typed Schemas (Pydantic), 7-State Lifecycle Machine, Safety Gate</p>
      </div>
      <div id="status-badge" class="badge badge-draft">DRAFT</div>
    </header>

    <!-- State Machine Visualizer (All 7 States) -->
    <div class="card" style="margin-bottom: 20px;">
      <h2>Lifecycle State Machine (All 7 States)</h2>
      <div class="state-flow" id="state-nodes">
        <div class="state-node active" id="node-draft">1. draft</div>
        <div class="state-node" id="node-awaiting_approval">2. awaiting_approval (Safety Gate)</div>
        <div class="state-node" id="node-running">3. running</div>
        <div class="state-node" id="node-paused">4. paused</div>
        <div class="state-node" id="node-succeeded">5. succeeded (Terminal)</div>
        <div class="state-node" id="node-cancelled">cancelled (Terminal)</div>
        <div class="state-node" id="node-failed">failed (Terminal)</div>
      </div>
    </div>

    <!-- Active Approval Gate (if triggered) -->
    <div id="approval-section" style="display: none;"></div>

    <!-- Execution Failure Notice (if state === 'failed') -->
    <div id="failure-section" style="display: none;"></div>

    <div class="grid">
      <!-- Plan & Steps execution column -->
      <div class="card">
        <h2>
          <span>Workflow Execution</span>
          <div style="display: flex; gap: 8px; flex-wrap: wrap;">
            <button class="btn btn-outline" onclick="loadFailingScenario()">Failing Scenario</button>
            <button class="btn btn-outline" onclick="resetPlan()">Reset Plan</button>
            <button class="btn btn-warning" id="pause-btn" style="display: none;" onclick="pausePlan()">Pause</button>
            <button class="btn btn-primary" id="run-btn" onclick="executePlan()">Run / Resume</button>
          </div>
        </h2>
        <div id="plan-info" style="font-size: 13px; color: var(--text-muted); margin-bottom: 16px;"></div>
        <div id="steps-container"></div>
      </div>

      <!-- Tools & Audit Logs column -->
      <div>
        <div class="card" style="margin-bottom: 20px;">
          <h2>Exactly Two Mock Tools</h2>
          <div style="margin-bottom: 12px;">
            <span class="tool-tag tag-safe">mock_task_checker</span>
            <span style="font-size: 12px; color: var(--text-muted);">Informational (Auto)</span>
          </div>
          <div>
            <span class="tool-tag tag-consequential">mock_report_generator</span>
            <span style="font-size: 12px; color: var(--text-muted);">Consequential (Gated)</span>
          </div>
        </div>

        <div class="card">
          <h2>Audit & Execution Logs</h2>
          <div class="logs-box" id="logs-container"></div>
        </div>
      </div>
    </div>
  </div>

  <script>
    const SESSION_TOKEN = "{SESSION_TOKEN}";

    function escapeHtml(str) {{
      if (str === null || str === undefined) return '';
      return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
    }}

    async function apiPost(endpoint, body = {{}}) {{
      const res = await fetch(endpoint, {{
        method: 'POST',
        headers: {{
          'Content-Type': 'application/json',
          'X-Session-Token': SESSION_TOKEN
        }},
        body: JSON.stringify(body)
      }});
      return res;
    }}

    async function fetchState() {{
      try {{
        const res = await fetch('/api/v1/state');
        const data = await res.json();
        render(data);
      }} catch (err) {{
        console.error("Failed to load state", err);
      }}
    }}

    function render(data) {{
      const {{ plan, state, pending_approval, logs }} = data;
      
      const badge = document.getElementById('status-badge');
      badge.textContent = escapeHtml(state.toUpperCase());
      badge.className = `badge badge-${{state}}`;

      const allStates = ['draft', 'awaiting_approval', 'running', 'paused', 'succeeded', 'cancelled', 'failed'];
      allStates.forEach(s => {{
        const el = document.getElementById(`node-${{s}}`);
        if (el) {{
          el.className = (s === state) ? 'state-node active' : 'state-node';
        }}
      }});

      // Show Pause button when running
      const pauseBtn = document.getElementById('pause-btn');
      if (pauseBtn) {{
        pauseBtn.style.display = (state === 'running') ? 'inline-block' : 'none';
      }}

      document.getElementById('plan-info').innerHTML = `
        <strong>Description:</strong> ${{escapeHtml(plan.description)}} &nbsp;|&nbsp; 
        <strong>Workflow ID:</strong> ${{escapeHtml(plan.workflow_id)}} &nbsp;|&nbsp;
        <strong>Run ID:</strong> <code>${{escapeHtml(plan.run_id)}}</code>
      `;

      const stepsDiv = document.getElementById('steps-container');
      stepsDiv.innerHTML = '';
      plan.steps.forEach(step => {{
        const isConsequential = step.is_consequential;
        const tagHtml = isConsequential
          ? '<span class="tool-tag tag-consequential">CONSEQUENTIAL</span>'
          : '<span class="tool-tag tag-safe">SAFE</span>';
        
        let outputHtml = '';
        if (step.output) {{
          outputHtml = `<div class="step-output"><strong>Output:</strong> ${{escapeHtml(JSON.stringify(step.output, null, 2))}}</div>`;
        }} else if (step.error) {{
          outputHtml = `<div class="step-output" style="color: #f87171;"><strong>Error:</strong> ${{escapeHtml(step.error)}}</div>`;
        }}

        stepsDiv.innerHTML += `
          <div class="step-item">
            <div class="step-header">
              <span class="step-name">${{escapeHtml(step.name)}}</span>
              <span class="step-meta">${{tagHtml}} Status: <strong>${{escapeHtml(step.status.toUpperCase())}}</strong></span>
            </div>
            <div class="step-meta">Tool: <code>${{escapeHtml(step.tool_name)}}</code> &nbsp;|&nbsp; Inputs: <code>${{escapeHtml(JSON.stringify(step.inputs))}}</code></div>
            ${{outputHtml}}
          </div>
        `;
      }});

      // Approval Banner
      const approvalDiv = document.getElementById('approval-section');
      if (pending_approval) {{
        approvalDiv.style.display = 'block';
        approvalDiv.innerHTML = `
          <div class="approval-banner">
            <h3>Human-in-the-Loop Safety Gate Triggered</h3>
            <p><strong>Step:</strong> ${{escapeHtml(pending_approval.step_id)}} &nbsp;|&nbsp; 
               <strong>Tool:</strong> <code>${{escapeHtml(pending_approval.tool_name)}}</code><br>
               <strong>Reason:</strong> ${{escapeHtml(pending_approval.reason)}}<br>
               <strong>Inputs:</strong> <code>${{escapeHtml(JSON.stringify(pending_approval.inputs))}}</code>
            </p>
            <div class="approval-actions">
              <label style="font-size: 12px; color: #fde68a;">Approver Identity:</label>
              <input type="text" id="reviewer-identity" class="input-field" value="Suhani A (SDE 3)" style="width: 170px;" />
              <button class="btn btn-success" onclick="resolveApproval('${{escapeHtml(pending_approval.approval_id)}}', 'approve')">Approve & Proceed</button>
              <button class="btn btn-danger" onclick="resolveApproval('${{escapeHtml(pending_approval.approval_id)}}', 'reject')">Reject & Halt</button>
            </div>
          </div>
        `;
      }} else {{
        approvalDiv.style.display = 'none';
      }}

      // Failure Banner
      const failureDiv = document.getElementById('failure-section');
      if (state === 'failed') {{
        const errText = data.error_message || (plan.steps.find(s => s.error) || {{}}).error || 'Execution encountered an unhandled failure.';
        failureDiv.style.display = 'block';
        failureDiv.innerHTML = `
          <div class="approval-banner" style="background: #450a0a; border-color: #ef4444;">
            <h3 style="color: #fca5a5;">Workflow Execution Failed (Handled Tool Error)</h3>
            <p style="color: #fecaca; margin-bottom: 0;"><strong>Diagnostic:</strong> ${{escapeHtml(errText)}}</p>
          </div>
        `;
      }} else {{
        failureDiv.style.display = 'none';
      }}

      // Update logs safely
      const logsDiv = document.getElementById('logs-container');
      logsDiv.innerHTML = logs.map(l => `<p><span class="ts">></span>${{escapeHtml(l)}}</p>`).join('');
      logsDiv.scrollTop = logsDiv.scrollHeight;
    }}

    async function executePlan() {{
      const res = await apiPost('/api/v1/agent/run');
      if (!res.ok) {{
        const err = await res.json();
        alert(err.error || 'Execution failed');
      }}
      fetchState();
    }}

    async function pausePlan() {{
      await apiPost('/api/v1/agent/pause');
      fetchState();
    }}

    async function resetPlan() {{
      await apiPost('/api/v1/agent/reset');
      fetchState();
    }}

    async function loadFailingScenario() {{
      await apiPost('/api/v1/agent/failing_scenario');
      fetchState();
    }}

    async function resolveApproval(approvalId, decision) {{
      const approverInput = document.getElementById('reviewer-identity');
      const reviewer = approverInput ? approverInput.value.trim() : 'User';
      
      const res = await apiPost('/api/v1/approvals', {{
        approval_id: approvalId,
        decision: decision,
        by: reviewer,
        comment: decision === 'approve' ? `Approved by ${{reviewer}}` : `Denied by ${{reviewer}}`
      }});
      if (!res.ok) {{
        const err = await res.json();
        alert(err.error || 'Decision failed');
      }}
      fetchState();
    }}

    fetchState();
    setInterval(fetchState, 1500);
  </script>
</body>
</html>
"""


class WorkflowHTTPHandler(BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, data: Dict[str, Any]) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        # No permissive CORS
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        global current_plan, current_sm
        if current_plan is None:
            init_demo_plan()

        if self.path == "/" or self.path.startswith("/?"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/api/v1/health":
            self._send_json(200, {
                "status": "healthy",
                "service": "agentic-workflow-engine",
                "version": "1.0.0"
            })
            return

        if self.path == "/api/v1/tools":
            tools_data = {
                name: {
                    "description": spec.description,
                    "is_consequential": spec.is_consequential,
                    "risk_level": spec.risk_level.value,
                    "input_requirements": spec.input_requirements,
                }
                for name, spec in registry.available_tools.items()
            }
            self._send_json(200, {"tools": tools_data})
            return

        if self.path == "/api/v1/state":
            pending_appr = None
            for req in reversed(list(executor.approval_requests.values())):
                if (req.workflow_id == current_plan.workflow_id and 
                    req.run_id == current_plan.run_id and 
                    req.status == ApprovalStatus.PENDING):
                    pending_appr = req.to_dict()
                    break

            error_msg = None
            if current_sm.current_state == WorkflowState.FAILED:
                failed_step = next((s for s in current_plan.steps if s.error), None)
                if failed_step:
                    error_msg = failed_step.error
                elif current_sm.history:
                    error_msg = current_sm.history[-1].reason

            self._send_json(200, {
                "plan": current_plan.to_dict(),
                "state": current_sm.current_state.value,
                "pending_approval": pending_appr,
                "error_message": error_msg,
                "logs": execution_logs,
            })
            return

        self._send_json(404, {"error": "Not Found"})

    def do_POST(self) -> None:
        global current_plan, current_sm
        if current_plan is None:
            init_demo_plan()

        # Fix 2: Require Content-Type application/json
        content_type = self.headers.get("Content-Type", "")
        if "application/json" not in content_type:
            self._send_json(415, {"error": "Unsupported Media Type: Content-Type must be application/json"})
            return

        # Fix 2: Validate CSRF session token
        client_token = self.headers.get("X-Session-Token", "")
        if not client_token or client_token != SESSION_TOKEN:
            self._send_json(403, {"error": "Forbidden: Invalid or missing X-Session-Token header"})
            return

        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len).decode("utf-8") if content_len > 0 else "{}"
        try:
            data = json.loads(body) if body else {}
        except Exception:
            data = {}

        if self.path == "/api/v1/agent/reset":
            init_demo_plan()
            self._send_json(200, {"message": "Plan reset to DRAFT."})
            return

        if self.path == "/api/v1/agent/failing_scenario":
            init_failing_plan()
            self._send_json(200, {"message": "Failing scenario initialized."})
            return

        if self.path == "/api/v1/agent/pause":
            if current_sm.current_state == WorkflowState.RUNNING:
                executor.pause(current_plan, current_sm)
                log_event("Workflow PAUSED by user.")
                self._send_json(200, {"message": "Workflow paused.", "state": current_sm.current_state.value})
            else:
                self._send_json(400, {"error": f"Cannot pause workflow in '{current_sm.current_state.value}' state."})
            return

        if self.path == "/api/v1/agent/run":
            if current_sm.is_terminal():
                msg = f"Cannot run: Workflow is in terminal state '{current_sm.current_state.value}'. Click Reset Plan."
                log_event(f"REJECTED: {msg}")
                self._send_json(400, {"error": msg})
                return

            log_event(f"Executing workflow (State: {current_sm.current_state.value})...")
            try:
                result = executor.execute(current_plan, current_sm)
                log_event(f"Execution complete. State is now: {result.final_state.value.upper()}. Executed: {result.executed_step_ids}")
                self._send_json(200, result.to_dict())
            except Exception as e:
                log_event(f"Execution failed with error: {str(e)}")
                self._send_json(400, {"error": str(e)})
            return

        if self.path == "/api/v1/approvals":
            req_id = data.get("approval_id") or data.get("request_id")
            decision = data.get("decision")
            by = data.get("by")
            comment = data.get("comment", "")

            # Fix 2: Decision must be strictly 'approve' or 'reject'
            if decision not in ("approve", "reject"):
                self._send_json(400, {"error": "Invalid or missing decision: must be exactly 'approve' or 'reject'"})
                return

            if not req_id:
                self._send_json(400, {"error": "Missing required 'approval_id'"})
                return

            # Fix 2: Wrap in try/except for KeyError, ValueError, InvalidStateTransitionError
            try:
                if decision == "approve":
                    executor.approve_request(req_id, by=by, comment=comment)
                    log_event(f"APPROVAL GRANTED for '{req_id}' by {by or 'Reviewer'}. Reason: {comment or 'None'}")
                else:
                    executor.reject_request(req_id, by=by, comment=comment)
                    log_event(f"APPROVAL DENIED for '{req_id}' by {by or 'Reviewer'}. Reason: {comment or 'None'}")

                # Automatically resume execution following approval/rejection
                result = executor.execute(current_plan, current_sm)
                log_event(f"Workflow resumed. Final State: {result.final_state.value.upper()}")
                self._send_json(200, {"approval_status": decision, "result": result.to_dict()})
            except KeyError as e:
                self._send_json(404, {"error": f"Unknown approval request ID: {str(e)}"})
            except ValueError as e:
                self._send_json(400, {"error": f"Invalid approval operation: {str(e)}"})
            except InvalidStateTransitionError as e:
                self._send_json(400, {"error": f"Invalid state transition: {str(e)}"})
            except Exception as e:
                self._send_json(500, {"error": f"Execution error: {str(e)}"})
            return

        self._send_json(404, {"error": "Not Found"})

    def log_message(self, format, *args):
        pass


def run_server(port: int = SERVER_PORT):
    init_demo_plan()
    server_address = (BIND_HOST, port)
    httpd = HTTPServer(server_address, WorkflowHTTPHandler)
    print(f"\n=======================================================")
    print(f"  Agentic Workflow Engine Server running at:")
    print(f"  --> http://{BIND_HOST}:{port}")
    print(f"=======================================================\n")
    httpd.serve_forever()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else SERVER_PORT
    run_server(port)
