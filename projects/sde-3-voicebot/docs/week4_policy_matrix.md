# Week 4 Tool-Risk Policy Matrix (Day 26)

This document defines the canonical tool-risk policy enforced by `ToolRegistry`, `PlanValidator` (`TOOL_POLICY_MATRIX`, `validate_tool_policy`, `enforce_registry_policies`), `ApprovalManager`, and `WorkflowExecutor`.

## Policy Matrix

| Tool | Risk Level | Approval Required | Required Permission Scope | Enforcement Rule |
|------|------------|-------------------|---------------------------|------------------|
| `mock_task_checker` | `informational` (Low) | No (`is_consequential=False`) | `task:read` | Auto-executable when `task:read` is granted; deny by default if scope is missing; idempotent (`max_retries=3`, `timeout_seconds=5.0`). Mock-only. |
| `mock_report_generator` | `sensitive` (Medium/High) | Yes (`is_consequential=True`) | `report:write` | Approval-gated: requires explicit human approval and `report:write` scope; non-idempotent (`max_retries=0`, `timeout_seconds=5.0`); blocked if pending, rejected, or expired. Mock-only. |

## Risk Level Definitions (`RiskLevel`)
- **`informational` / `low`**: Read-only or simulated status inspection with no external side effects. Auto-executed when required scopes are granted.
- **`sensitive`**: Consequential simulated state mutation (e.g., generating mock reports). Requires explicit human approval (`AWAITING_APPROVAL` -> `APPROVED`) and required permission scopes before execution.
- **`critical`**: Destructive or high-impact operations (e.g., file deletion). Strictly requires explicit human approval and authorized scopes; unsupported destructive reasoning actions are rejected at proposal creation. *(Note: No `critical`-risk tool is registered in the production 2-tool matrix because only the two harmless mock tools `mock_task_checker` and `mock_report_generator` are permitted.)*

## Enforcement Rules
1. **Deny by default**: If `granted_scopes` is `None` or omits any scope in `ToolSpec.required_scopes`, `PlanValidator` raises `PermissionScopeError` before execution.
2. **Approval gating**: Tools with `risk_level` in `{sensitive, critical}` (or `is_consequential=True`) cannot execute without an `APPROVED`, unexpired, unconsumed `ApprovalRequest`.
3. **Rejected approvals**: Rejected approvals transition the workflow to `CANCELLED`, save a terminal checkpoint, emit `workflow_cancelled`, and block `execute()` and `resume()`.
4. **Unregistered tools**: Any tool outside the allow-listed `ToolRegistry` raises `UnknownToolError` before execution.
5. **Immutable risk metadata**: Callers cannot lower a tool's `risk_level` or `approval_required` status via `step.inputs` (unexpected arguments raise `ToolArgumentError`; `WorkflowExecutor` reads `ToolSpec` directly).
6. **Policy violation auditing**: Plan validation and policy rejections record safe `policy_violation` / `validation_rejected` / `execution_blocked` `AuditEvent` entries without exposing raw sensitive inputs.
7. **Mock mode**: All registered tools operate strictly in mock mode with no external network calls, real file writes, or OS control.
