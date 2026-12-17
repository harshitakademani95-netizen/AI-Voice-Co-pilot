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
    CheckpointError,
    DuplicateExecutionError,
    ExecutionTimeoutError,
    IdempotencyRecord,
    IdempotencyStatus,
    InvalidPlanError,
    PermissionScopeError,
    PlanValidationError,
    ProgressEvent,
    ProposalError,
    ProposalModificationError,
    ProposalStatus,
    ProposedStep,
    ReasoningProposal,
    RecoveryError,
    RiskLevel,
    StepStatus,
    ToolArgumentError,
    ToolSpec,
    UnknownToolError,
    WorkflowCancelledError,
    WorkflowCheckpoint,
    WorkflowPlan,
    WorkflowProposal,
    WorkflowResult,
    WorkflowState,
    WorkflowStep,
)
from agentic_workflow.persistence import (
    CheckpointStore,
    IdempotencyStore,
    ProposalStore,
    derive_idempotency_key,
)
from agentic_workflow.progress import ProgressEmitter
from agentic_workflow.proposals import (
    ProposalNotFoundError,
    ProposalService,
    ReasoningProposalAdapter,
    SUPPORTED_REASONING_ACTIONS,
)
from agentic_workflow.session_pipeline import SessionWorkflowPipeline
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
    TOOL_POLICY_MATRIX,
    PlanValidationError,
    PlanValidator,
    PermissionScopeError,
    ToolArgumentError,
    UnknownToolError,
    enforce_registry_policies,
    validate_plan,
    validate_tool_policy,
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
from agentic_workflow.replay import (
    SUPPORTED_REPLAY_SCENARIOS,
    load_replay_fixture,
    record_workflow_replay,
    run_replay_fixture,
)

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
    "TOOL_POLICY_MATRIX",
    "ToolArgumentError",
    "UnknownToolError",
    "enforce_registry_policies",
    "validate_plan",
    "validate_tool_policy",
    # Week 4 Replay
    "SUPPORTED_REPLAY_SCENARIOS",
    "load_replay_fixture",
    "record_workflow_replay",
    "run_replay_fixture",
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
    # Week 3 (Days 15-18)
    "CheckpointError",
    "CheckpointStore",
    "DuplicateExecutionError",
    "IdempotencyRecord",
    "IdempotencyStatus",
    "IdempotencyStore",
    "ProgressEmitter",
    "ProgressEvent",
    "ProposalError",
    "ProposalModificationError",
    "ProposalNotFoundError",
    "ProposalService",
    "ReasoningProposalAdapter",
    "SUPPORTED_REASONING_ACTIONS",
    "SessionWorkflowPipeline",
    "WorkflowProposal",
    "ProposalStatus",
    "ProposalStore",
    "ProposedStep",
    "ReasoningProposal",
    "RecoveryError",
    "WorkflowCheckpoint",
    "derive_idempotency_key",
]
