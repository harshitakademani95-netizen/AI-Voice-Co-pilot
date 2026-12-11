"""
Agentic Workflow Engine Package (Workstream W4).

Week 1 — Foundation:
- Typed workflow schemas (WorkflowPlan, WorkflowStep, ToolSpec, ApprovalRequest, WorkflowResult)
- State machine with documented transitions (7 states)
- Exactly two harmless mock tools (mock_task_checker, mock_report_generator)
- Workflow executor with default-to-awaiting-approval safety gate

Week 2 — Plan Validation, Approval Policy, Safe Executor:
- PlanValidator with dependency, cycle, argument, and permission-scope checks
- ApprovalManager with TTL expiry, audit log, rejection/approval lifecycle
- SafeExecutor with timeouts, bounded retries (idempotent only), cancellation support
"""

from agentic_workflow.schemas import (
    ApprovalExpiredError,
    ApprovalRequest,
    ApprovalStatus,
    AuditEvent,
    ExecutionTimeoutError,
    InvalidPlanError,
    PermissionScopeError,
    PlanValidationError,
    RiskLevel,
    StepStatus,
    ToolArgumentError,
    ToolSpec,
    UnknownToolError,
    WorkflowCancelledError,
    WorkflowPlan,
    WorkflowResult,
    WorkflowState,
    WorkflowStep,
)
from agentic_workflow.state_machine import (
    InvalidStateTransitionError,
    StateTransitionRecord,
    WorkflowStateMachine,
)
from agentic_workflow.tools import (
    REPORT_GENERATOR_SPEC,
    TASK_CHECKER_SPEC,
    ToolExecutionError,
    ToolRegistry,
    mock_report_generator,
    mock_task_checker,
    reset_mock_tools_state,
)
from agentic_workflow.executor import (
    CancellationToken,
    StepExecutionRecord,
    WorkflowExecutor,
)
from agentic_workflow.validator import (
    PlanValidationError,
    PlanValidator,
    PermissionScopeError,
    ToolArgumentError,
    UnknownToolError,
    validate_plan,
)
from agentic_workflow.approval_policy import (
    ApprovalAlreadyResolvedError,
    ApprovalError,
    ApprovalExpiredError,
    ApprovalManager,
    ApprovalNotFoundError,
    ExecutionBlockedError,
)
from agentic_workflow.safe_executor import SafeExecutor

__all__ = [
    "WorkflowPlan",
    "WorkflowStep",
    "ToolSpec",
    "ApprovalRequest",
    "WorkflowResult",
    "WorkflowState",
    "StepStatus",
    "RiskLevel",
    "ApprovalStatus",
    "InvalidPlanError",
    "WorkflowStateMachine",
    "InvalidStateTransitionError",
    "StateTransitionRecord",
    "ToolRegistry",
    "TASK_CHECKER_SPEC",
    "REPORT_GENERATOR_SPEC",
    "mock_task_checker",
    "mock_report_generator",
    "ToolExecutionError",
    "reset_mock_tools_state",
    "WorkflowExecutor",
    # Week 2
    "PlanValidationError",
    "PlanValidator",
    "PermissionScopeError",
    "ToolArgumentError",
    "UnknownToolError",
    "validate_plan",
    "AuditEvent",
    "ApprovalAlreadyResolvedError",
    "ApprovalError",
    "ApprovalExpiredError",
    "ApprovalManager",
    "ApprovalNotFoundError",
    "ExecutionBlockedError",
    "CancellationToken",
    "SafeExecutor",
    "StepExecutionRecord",
]
