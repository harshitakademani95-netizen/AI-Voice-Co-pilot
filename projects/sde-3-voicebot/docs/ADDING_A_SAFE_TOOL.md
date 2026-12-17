# Adding a Safe Tool – Development Guide (Day 29)

This guide explains how to implement, register, policy-classify, and test a new tool in the Agentic Workflow Engine without bypassing security boundaries.

---

## 1. Tool Architecture
- **Tool Handler**: A Python callable accepting `inputs: Dict[str, Any]` and returning a JSON-serializable `Dict[str, Any]`.
- **Contract (`ToolSpec`)** (`agentic_workflow/schemas.py`): Declares `name`, `description`, `input_requirements`, `is_consequential`, `risk_level` (`RiskLevel`), `idempotent`, `timeout_seconds`, `max_retries`, and `required_scopes`.
- **Registry (`ToolRegistry`)** (`agentic_workflow/tools.py`): Holds the allow-listed `_specs` and `_tools` mappings. Unknown tools are rejected with `UnknownToolError`.
- **Validation & Policy (`PlanValidator`, `TOOL_POLICY_MATRIX`)** (`agentic_workflow/validator.py`): Validates plan structure, dependencies, cycles, tool registration, `input_requirements` (missing/wrong-type/unexpected keys), `validate_tool_policy(spec)`, and `required_scopes` (deny by default) **before** execution.
- **Executor (`WorkflowExecutor`)** (`agentic_workflow/executor.py`): Enforces approval gating for consequential/high-risk tools, timeouts (`ToolSpec.timeout_seconds`), bounded retries (`ToolSpec.idempotent` & `ToolSpec.max_retries`), idempotency keys, checkpointing, and audit/progress events.

---

## 2. Safe Tool Implementation Procedure
1. **Define purpose and boundaries**: Keep tools single-purpose and mock-safe (no real external side effects in test/mock mode).
2. **Identify minimum required inputs**: List only essential parameters in `ToolSpec.input_requirements`.
3. **Reuse existing schemas**: Use `ToolSpec` and `RiskLevel` from `agentic_workflow/schemas.py` — never define duplicate spec/risk classes.
4. **Implement strict input validation**: Declare `"type"` (`"string"`, `"object"`, etc.) and `"optional"` flags in `input_requirements`; `ToolRegistry.validate_arguments()` rejects missing, invalid-type, and unexpected keys (`InvalidArgumentsError` / `ToolArgumentError`).
5. **Never trust user-supplied auth context**: Ignore or reject any caller input attempting to pass `granted_scopes`, `risk_level`, or `is_consequential` inside `inputs`.
6. **Register via `ToolRegistry`**: Register the `(ToolSpec, handler)` pair via `ToolRegistry._register(...)`.
7. **Assign the accurate `RiskLevel`**: Use `INFORMATIONAL`/`LOW` for read-only inspection, `SENSITIVE` for state mutation, and `CRITICAL` for destructive actions.
8. **Add to `TOOL_POLICY_MATRIX`** (`agentic_workflow/validator.py` & `docs/week4_policy_matrix.md`): Every registered tool **must** have a matching entry in `TOOL_POLICY_MATRIX`; otherwise `enforce_registry_policies()` and `tests/test_week4_policy_matrix.py` will fail.
9. **Specify `required_scopes`**: Apply least-privilege scopes (e.g., `["inventory:read"]` rather than wildcard scopes).
10. **Specify `is_consequential`**: Must be `True` whenever `risk_level` is `SENSITIVE` or `CRITICAL`.
11. **Add unit tests**: Verify valid execution, invalid inputs, and return shape.
12. **Add failure-injection tests** (`tests/test_week4_failure_injection.py` pattern): Verify cycle rejection, argument tampering, duplicates, timeouts, and rejected approvals with execution spies.
13. **Add authorization & approval tests**: Verify missing scopes (`PermissionScopeError`), pending approval (`AWAITING_APPROVAL`), and rejected approval (`CANCELLED`).
14. **Verify audit events**: Confirm `policy_violation`, `step_started`, `step_completed`/`step_failed`, and `step_timed_out` are recorded without exposing sensitive arguments.
15. **Run the complete regression suite**: Run `python -m pytest -q`.

---

## 3. Security Requirements
- **Least privilege**: Grant only the minimum `required_scopes` needed.
- **Input validation**: Reject unexpected keys and invalid types before invoking handlers.
- **Permission scope enforcement**: `granted_scopes=None` or `[]` denies tools that require scopes.
- **Approval enforcement**: Consequential tools (`SENSITIVE`/`CRITICAL`) must be gated behind `ApprovalManager` and atomic `acquire_for_execution`.
- **Duplicate handling & timeouts**: Set `idempotent=False, max_retries=0` for non-idempotent tools and set an explicit `timeout_seconds`.
- **Safe errors & audit logging**: Never log credentials, tokens, or raw sensitive payloads in exceptions or `AuditEvent` records.

---

## 4. Testing Requirements
Every new tool must be verified for:
1. Valid arguments -> succeeds (when authorized and approved).
2. Missing, wrong-type, or unexpected arguments -> `ToolArgumentError` before handler runs.
3. Missing required permission scopes -> `PermissionScopeError` before handler runs.
4. Missing approval (if consequential) -> pauses at `AWAITING_APPROVAL` with 0 handler calls.
5. Rejected approval -> `CANCELLED` with 0 handler calls and `resume()` blocked.
6. Duplicate invocation -> idempotency prevents double execution.
7. Timeout -> `ExecutionTimeoutError` transitions workflow to `FAILED`, records `step_timed_out`, and blocks downstream steps.
8. Policy matrix registration -> `enforce_registry_policies(registry)` passes.

---

## 5. Harmless Mock-Tool Example (Isolated Pattern)
> Note: The production `ToolRegistry` intentionally registers only `mock_task_checker` and `mock_report_generator`. The snippet below illustrates the exact contract and test pattern in an isolated registry:

```python
from agentic_workflow.schemas import RiskLevel, ToolSpec
from agentic_workflow.tools import ToolExecutionError, ToolRegistry
from agentic_workflow.validator import TOOL_POLICY_MATRIX, validate_tool_policy

MOCK_HEALTH_PROBE_SPEC = ToolSpec(
    name="mock_health_probe",
    description="Returns simulated service health status (harmless, read-only).",
    input_requirements={"service_name": {"type": "string", "description": "Target service name"}},
    is_consequential=False,
    risk_level=RiskLevel.INFORMATIONAL,
    idempotent=True,
    timeout_seconds=3.0,
    max_retries=2,
    required_scopes=["health:read"],
)

def mock_health_probe(inputs: dict) -> dict:
    service = inputs.get("service_name")
    if not isinstance(service, str) or not service.strip():
        raise ToolExecutionError("service_name must be a non-empty string.")
    return {"status": "success", "service_name": service, "healthy": True, "simulated": True}

# Policy matrix entry (required before PlanValidator / enforce_registry_policies passes)
# TOOL_POLICY_MATRIX["mock_health_probe"] = {
#     "risk_level": RiskLevel.INFORMATIONAL,
#     "approval_required": False,
#     "required_scopes": ["health:read"],
#     "idempotent": True,
#     "mock_only": True,
#     "enforcement_rule": "Auto-executable when 'health:read' is granted; deny by default otherwise.",
# }
```

---

## 6. Common Mistakes to Avoid
1. **Registering a tool without a `TOOL_POLICY_MATRIX` entry**: Causes `enforce_registry_policies()` and `tests/test_week4_policy_matrix.py` to fail.
2. **Using overly broad scopes**: Avoid generic `"admin"` or `"*"` scopes for read-only tools.
3. **Skipping approval checks**: Setting `is_consequential=False` on a `SENSITIVE`/`CRITICAL` tool violates `validate_tool_policy()` and `PlanValidator`.
4. **Trusting user-controlled risk metadata**: Never read `risk_level` or `granted_scopes` from `step.inputs`.
5. **Performing side effects before validation**: Always let `PlanValidator` and `ToolRegistry.validate_arguments()` run before any state change.
6. **Logging sensitive arguments**: Never include raw user payloads, passwords, or Bearer tokens in `AuditEvent` or error strings.
7. **Creating duplicate schemas**: Always reuse `ToolSpec`, `WorkflowStep`, `WorkflowPlan`, and `RiskLevel` from `agentic_workflow/schemas.py`.
