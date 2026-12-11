# Week 2 Pull Request — W4 Agentic Workflow: Plan Validation, Tool Registry, Approval Logic & Safe Executor

## 1. Project Overview
This PR completes **Workstream W4 (Week 2)** for the AI Voice Copilot Agentic Workflow Engine, building directly on the Week 1 foundation (`schemas.py`, `state_machine.py`, `tools.py`, `executor.py`, `server.py`) without duplicating schemas or breaking Week 1 APIs.

## 2. Week 2 Implementation Details
- **Canonical Executor & Consolidation**:
  - Consolidated `WorkflowExecutor` (`agentic_workflow/executor.py`) as the single canonical execution engine used by both `server.py` and `demo_week2.py`.
  - Retained `SafeExecutor` (`agentic_workflow/safe_executor.py`) as a backward-compatible adapter subclassing `WorkflowExecutor`.
  - Consolidated `CancellationToken` into a single canonical definition in `agentic_workflow/executor.py` (re-exported by `safe_executor.py` and `agentic_workflow/__init__.py`).
  - Consolidated audit events onto the canonical Pydantic `AuditEvent` schema (`agentic_workflow/schemas.py`), removing the parallel `ApprovalAuditEvent` class.
  - Unified approval storage on `ApprovalManager` (`agentic_workflow/approval_policy.py`), which `WorkflowExecutor` uses as its backing approval store.

## 3. Plan Validation
- `WorkflowPlan.validate_plan_integrity` (`agentic_workflow/schemas.py`) and `PlanValidator` (`agentic_workflow/validator.py`) validate:
  - Non-empty steps and unique `step_id`s
  - Self-dependencies and missing/unknown dependencies
  - Cyclic dependencies via DFS **before** forward-order checks, reporting the exact cycle path (e.g., `s1 -> s2 -> s1` or `s1 -> s2 -> s3 -> s1`)
  - Forward-only dependency ordering
  - Tool allow-listing, argument validation, and permission scopes

## 4. Tool Registry & Permission Enforcement
- `ToolRegistry` (`agentic_workflow/tools.py`) strictly allow-lists only two harmless in-memory mock tools: `mock_task_checker` and `mock_report_generator`.
- Unknown tools, missing required arguments, unexpected arguments, and invalid argument types are rejected with `UnknownToolError` / `ToolArgumentError` / `InvalidArgumentsError`.
- Permission scopes (`spec.required_scopes`) are enforced **deny-by-default** when `granted_scopes` is `None` or missing required scopes.

## 5. Approval & Expiry Logic
- Consequential steps (`is_consequential=True` or `spec.is_consequential=True`) pause in `AWAITING_APPROVAL` until explicitly approved.
- `ApprovalManager` enforces configurable TTL expiry, single-use consumption (`is_consumed` + `consumed_approval_ids`), and immutable resolution.
- Rejected and expired approvals transition the workflow to `CANCELLED`, record an `execution_blocked` audit event, and guarantee zero tool invocations.

## 6. Safe Executor Behaviour (Timeouts, Retries, Cancellation)
- Per-tool `ToolSpec` settings govern execution:
  - `spec.idempotent`: only idempotent tools are eligible for retries; non-idempotent tools never retry.
  - `spec.max_retries`: caps retry attempts (bounded at 3) without being overridden by a higher global retry setting.
  - `spec.timeout_seconds`: enforced per attempt via `process_runner.run_tool_isolated` (OS subprocess isolation with thread fallback for unpicklable test mocks).
- `CancellationToken` is checked before execution, during isolated tool execution, and during retry waits (`Event.wait`), halting immediately without duplicate final results.

## 7. Audit Logging
- All lifecycle, approval, expiry, blocking, timeout, retry, cancellation, and step events are recorded via `AuditEvent` without raw tool inputs, secrets, or sensitive user data.

## 8. Demo Instructions
Run the Week 2 mock demonstration from the `AI voicebot` directory:
```bash
python demo_week2.py
```
This runs:
1. **Approved Workflow**: validates, pauses at `mock_report_generator`, approves, resumes, completes (`SUCCEEDED`), and verifies 1 mock report generated.
2. **Rejected Workflow**: validates, pauses, rejects, resumes, cancels (`CANCELLED`), and verifies 0 mock reports generated.

## 9. Testing Evidence
- Full W4 unit, policy, hardening, server API, and completion test suites pass in mock mode (run after final edits).
- See `tests/test_executor.py`, `tests/test_server_api.py`, `tests/test_week2_policy.py`, `tests/test_w4_hardening.py`, and `tests/test_week2_completion.py`.

## 10. Known Limitations
- All tools are in-memory mock tools (`mock_task_checker`, `mock_report_generator`); no external network calls or real system actions are performed.
- Local server persistence uses `data/workflow_state.json` (excluded from Git via `.gitignore`), which is single-node local JSON storage.
