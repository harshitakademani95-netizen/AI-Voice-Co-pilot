# Week 4 Workflow Operational Runbook (Day 28)

## 1. Project Overview
The **Agentic Workflow Engine (W4)** orchestrates validated, permission-scoped, approval-gated, and recoverable multi-step mock workflows inside the AI Voice Co-Pilot project.

### Core Components
- **Schemas & State Machine** (`agentic_workflow/schemas.py`, `agentic_workflow/state_machine.py`): Defines `WorkflowPlan`, `WorkflowStep`, `ToolSpec`, `ApprovalRequest`, `ReasoningProposal`, `WorkflowCheckpoint`, `AuditEvent`, `ProgressEvent`, `WorkflowResult`, and the 7-state `WorkflowStateMachine` (`draft`, `awaiting_approval`, `running`, `paused`, `succeeded`, `failed`, `cancelled`).
- **Allow-Listed Tool Registry** (`agentic_workflow/tools.py`): Holds exclusively two harmless mock tools (`mock_task_checker`, `mock_report_generator`).
- **Validator & Policy Matrix** (`agentic_workflow/validator.py`): Enforces `PlanValidator`, `TOOL_POLICY_MATRIX`, `validate_tool_policy`, `enforce_registry_policies`, DFS cycle detection, argument schema checks, and deny-by-default permission scopes.
- **Approval & Execution Engine** (`agentic_workflow/approval_policy.py`, `agentic_workflow/executor.py`, `agentic_workflow/safe_executor.py`): Enforces single-use atomic approval acquisition (`acquire_for_execution`), TTL expiry, per-tool timeouts, bounded retries (idempotent tools only), cancellation (`CancellationToken`), checkpointing, idempotency leases, audit logging, and progress emission (`agentic_workflow/progress.py`).
- **Proposals & Session Pipeline** (`agentic_workflow/proposals.py`, `agentic_workflow/session_pipeline.py`, `src/routes/sessions.py`, `src/core/auth.py`): Bridges `MockReasoningEngine` (`ReasoningResult`) to validated `ReasoningProposal` objects bound to owning `session_id`s.
- **Persistence** (`agentic_workflow/persistence.py`): Atomic JSON persistence via `_atomic_replace` for `CheckpointStore`, `ProposalStore`, `WorkflowStateStore`, and lease-based `IdempotencyStore`.

### Workflow Lifecycle
1. **Plan / Proposal Creation**: Steps are validated for uniqueness, valid dependencies, acyclicity, registered tools, argument schemas, and `TOOL_POLICY_MATRIX` invariants without executing tools.
2. **Approval Gate**: Consequential (`sensitive` / `critical` or `is_consequential=True`) steps/proposals enter `AWAITING_APPROVAL` and cannot execute until explicitly approved.
3. **Authorized Execution**: `WorkflowExecutor.execute()` checks scopes, acquires idempotency leases (`try_acquire`), runs tools within `ToolSpec.timeout_seconds` and bounded retries, checkpoints after each boundary, and emits `ProgressEvent` and `AuditEvent` records.
4. **Completion / Terminal States**: Workflows reach `SUCCEEDED`, `FAILED`, or `CANCELLED` (terminal states cannot be restarted via `execute()` or `resume()`).

---

## 2. Prerequisites
- **Python**: `>= 3.10` (verified on Python `3.14.7`, see `pyproject.toml`).
- **Dependencies** (`requirements.txt`):
  - `pydantic>=2.0.0,<3.0.0`
  - `pytest>=7.0.0`
  - `fastapi>=0.110.0,<1.0.0`
  - `uvicorn>=0.30.0,<1.0.0`
  - `httpx>=0.27.0`
- **Persistence / Database**: No external database or migration step is required. State is persisted atomically as JSON files under `data/` (`data/workflow_state.json`, `data/proposals/`, `data/checkpoints/`), and sessions use `InMemorySessionRepository`.

---

## 3. Clean Setup Instructions

### Windows PowerShell
```powershell
git clone https://github.com/harshitakademani95-netizen/AI-Voice-Co-pilot.git
cd "AI-Voice-Co-pilot"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Configure local auth and optional state paths (do not commit secrets)
$env:W4_REVIEWER_PASSWORD = "<set-reviewer-password>"
$env:W4_ADMIN_PASSWORD = "<set-admin-password>"
$env:W4_VIEWER_PASSWORD = "<set-viewer-password>"
$env:W4_SESSION_AUTH_TOKEN = "<set-local-bearer-token>"

# Start the W4 local dashboard server (port 8000)
python server.py

# Or start the FastAPI session API server (port 8001)
uvicorn src.app:app --host 127.0.0.1 --port 8001
```

### Linux / macOS (`bash` / `zsh`)
```bash
git clone https://github.com/harshitakademani95-netizen/AI-Voice-Co-pilot.git
cd AI-Voice-Co-pilot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export W4_REVIEWER_PASSWORD="<set-reviewer-password>"
export W4_ADMIN_PASSWORD="<set-admin-password>"
export W4_VIEWER_PASSWORD="<set-viewer-password>"
export W4_SESSION_AUTH_TOKEN="<set-local-bearer-token>"

python server.py
# Or: uvicorn src.app:app --host 127.0.0.1 --port 8001
```

---

## 4. Authentication and Permissions
- **FastAPI Session Routes** (`src/core/auth.py`, `src/routes/sessions.py`):
  - Supports HTTP Bearer (`Authorization: Bearer <token>`) and HTTP Basic (`Authorization: Basic <base64>`) verified via `hmac.compare_digest`.
  - Roles:
    - `reviewer` / `admin`: `session:read`, `session:write`, `proposal:approve`, `proposal:reject`, `proposal:execute`.
    - `viewer`: `session:read` only (receives `403 Forbidden` on session creation, transcript processing, approval, rejection, and execution).
  - Unauthenticated requests receive `401 Unauthorized`.
  - Actor identity (`decided_by` / `approved_by`) is derived strictly from the verified authentication context, never from request body fields.
  - Session ownership (`ReasoningProposal.session_id`) is persisted and enforced on every approve/reject/execute call (`403 Forbidden` on cross-session access).
- **W4 Dashboard Server** (`server.py`):
  - Enforces `Host` header validation (`127.0.0.1`, `localhost`, `[::1]`), `POST /api/v1/auth/login`, Bearer/Basic authentication on proposal and approval endpoints, and `X-Session-Token` CSRF protection.
- **Credential Hygiene**: Configure credentials via environment variables (`W4_REVIEWER_PASSWORD`, `W4_ADMIN_PASSWORD`, `W4_VIEWER_PASSWORD`, `W4_SESSION_AUTH_TOKEN`). Never commit `.env` files, passwords, or tokens.

---

## 5. Running Workflows

### Via FastAPI Session API (`src.app:app`)
1. **Verify auth**: `GET /sessions/auth/me` with `Authorization` header.
2. **Create a session**: `POST /sessions` (`session:write` required) -> returns `session_id`.
3. **Process transcript / create proposal**: `POST /sessions/{session_id}/process-transcript` (`session:write` required) or `POST /sessions/{session_id}/proposals/multi-step` -> validates plan via `PlanValidator` and returns a `PENDING` `ReasoningProposal`.
4. **Approve or reject**: `POST /sessions/{session_id}/proposals/{proposal_id}/approve` (`proposal:approve`) or `/reject` (`proposal:reject`).
5. **Execute**: `POST /sessions/{session_id}/proposals/{proposal_id}/execute` (`proposal:execute`) -> atomically consumes approval (`acquire_for_execution`), runs `WorkflowExecutor`, and returns `WorkflowResult` plus `progress_events`.

### Via W4 Dashboard (`server.py`)
- Open `http://127.0.0.1:8000`, sign in via Local Auth, generate a proposal (`POST /api/v1/proposals`), approve/reject (`/api/v1/proposals/<id>/approve|reject`), execute (`/api/v1/proposals/<id>/execute`), and monitor live state (`/api/v1/agent/state`) and logs.

### Via Python Demo Scripts
```powershell
python demo_week3.py
python demo_week4.py
```

---

## 6. Failure Handling and Recovery
- **Cyclic Plans & Invalid Arguments**: Rejected upfront in `PlanValidator` / `WorkflowPlan` before any tool runs; `WorkflowExecutor` records a `policy_violation` `AuditEvent`.
- **Duplicate Submissions**: `IdempotencyStore` derives deterministic keys (`derive_idempotency_key(workflow_id, step_id)`). Completed steps return cached outputs (`duplicate_execution_prevented`); active `IN_PROGRESS` keys block concurrent duplicates.
- **Tool Timeouts**: Enforced via `ToolSpec.timeout_seconds` (or step override). Timed-out steps transition to `FAILED`, record `step_timed_out` audit events, and block downstream dependent steps.
- **Rejected & Expired Approvals**: Transition workflow to `CANCELLED`, persist a terminal checkpoint, emit a single `workflow_cancelled` progress event, and block both `execute()` and `resume()`.
- **Checkpoint Recovery (Automatic vs Manual)**:
  - *Automatic*: Bounded retries for idempotent tools (`ToolSpec.idempotent=True`, up to `ToolSpec.max_retries`) and stale `IN_PROGRESS` lease recovery (`recover_stale_in_progress`) after lease expiry.
  - *Manual*: After fixing the root cause of a failed step, invoke `executor.resume(workflow_id, granted_scopes=...)`. Completed steps are skipped via checkpoint/idempotency state, and only incomplete/eligible failed steps run.

---

## 7. Troubleshooting
| Symptom | Likely Cause | Safe Resolution |
|---|---|---|
| `HTTP 401 Unauthorized` | Missing/invalid `Authorization` header or expired token | Re-authenticate via `GET /sessions/auth/me` or `POST /api/v1/auth/login` |
| `HTTP 403 Forbidden` | `viewer` role lacking permission, or cross-session proposal access | Use an authorized `reviewer`/`admin` account and the owning `session_id` |
| `HTTP 409 Conflict` on execute | Proposal is `PENDING`, `REJECTED`, `EXPIRED`, `EXECUTED`, or tampered (`plan_hash` mismatch) | Create a fresh proposal and approve within TTL |
| `PermissionScopeError` | `granted_scopes` omits a tool's `required_scopes` | Supply the required scopes (`task:read`, `report:write`) |
| `WinError 10013` in sandboxed tests | Restricted sandbox blocks loopback socket binding | Run `ThreadingHTTPServer` tests outside the sandbox |

---

## 8. Security and Operational Precautions
- **Allow-list only**: Unregistered tools raise `UnknownToolError` before execution.
- **No policy bypasses**: Approval gates, `TOOL_POLICY_MATRIX`, and permission scopes are enforced server-side before tool invocation.
- **Secret protection**: Audit events and progress events exclude raw sensitive inputs/credentials; `web/app.js` keeps auth strictly in memory.
- **Mock-only execution**: Never connect real external APIs, emails, or OS control to tests or demos.

---

## 9. Shutdown and Cleanup
- **Graceful shutdown**: Press `Ctrl+C` in the terminal running `server.py` or `uvicorn`. Active workflows can also be cancelled cleanly via `POST /api/v1/agent/cancel`.
- **Preserving runtime state**: Do **not** delete `data/workflow_state.json`, `data/proposals/`, or `data/checkpoints/` unless intentionally resetting local state (they are gitignored).
- **Test cleanup**: Pytest suites use `tmp_path` and `reset_mock_tools_state()`; `demo_week4.py` cleans up only its own temporary directory.
