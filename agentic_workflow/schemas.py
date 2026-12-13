"""
Typed Workflow Schemas for the Agentic Workflow Engine (W4).

Provides five formal Pydantic schemas:
1. WorkflowPlan: Workflow ID, run ID, description, ordered steps, and relevant metadata.
2. WorkflowStep: Step ID, action/tool name, inputs, and required execution information.
3. ToolSpec: Tool name, description, input requirements, and approval/safety metadata.
4. ApprovalRequest: Approval ID, run ID, associated workflow/step, reason, status, approver, and decision details.
5. WorkflowResult: Workflow ID, final/current status, step outputs, errors, and execution summary.

Strict validation is enforced on all schemas:
- model_config extra="forbid" on all schemas
- Missing required fields raise ValidationError
- Duplicate step IDs rejected with InvalidPlanError
- Dependencies must appear earlier in the step list
- Cyclic dependencies rejected with InvalidPlanError
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class WorkflowState(str, Enum):
    """Seven lifecycle states of the workflow engine."""
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(str, Enum):
    """Lifecycle status for an individual workflow step."""
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class RiskLevel(str, Enum):
    """Risk rating determining safety and approval requirements."""
    INFORMATIONAL = "informational"
    LOW = "low"
    SENSITIVE = "sensitive"
    CRITICAL = "critical"


class ApprovalStatus(str, Enum):
    """Status of a human-in-the-loop approval decision."""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class InvalidPlanError(ValueError):
    """Raised when a workflow plan fails semantic or structural validation."""
    pass


class PlanValidationError(InvalidPlanError):
    """Raised when a workflow plan fails semantic or structural validation."""
    pass


class ToolArgumentError(PlanValidationError):
    """Raised when a step's inputs do not satisfy the tool's input_requirements."""
    pass


class PermissionScopeError(PlanValidationError):
    """Raised when a step requires permission scopes not granted."""
    pass


class UnknownToolError(PlanValidationError):
    """Raised when a step references a tool not in the registry."""
    pass


class ApprovalExpiredError(Exception):
    """Raised when an approval request has expired."""
    pass


class ExecutionTimeoutError(Exception):
    """Raised when tool execution exceeds the configured timeout."""
    pass


class WorkflowCancelledError(Exception):
    """Raised when a workflow or step is cancelled."""
    pass


class CheckpointError(Exception):
    """Raised when a workflow checkpoint is missing, corrupted, or incompatible."""
    pass


class RecoveryError(Exception):
    """Raised when workflow recovery from a checkpoint fails."""
    pass


class DuplicateExecutionError(Exception):
    """Raised when a concurrent duplicate step execution is blocked."""
    pass


class ProposalError(Exception):
    """Raised when a reasoning proposal fails validation, lookup, or authorization."""
    pass


class ProposalModificationError(ProposalError):
    """Raised when a reasoning proposal was modified after approval."""
    pass


class ProposalStatus(str, Enum):
    """Lifecycle status of a reasoning proposal."""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTED = "executed"


class ToolSpec(BaseModel):
    """
    Schema 3: ToolSpec
    Formal declaration of tool capabilities, input schema, and safety metadata.
    """
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, description="Unique identifier for the tool")
    description: str = Field(..., description="Human-readable explanation of tool functionality")
    input_requirements: Dict[str, Any] = Field(
        default_factory=dict,
        description="Schema defining expected input arguments and parameter constraints"
    )
    is_consequential: bool = Field(
        default=False,
        description="Flag indicating if actions with this tool are consequential and require approval"
    )
    risk_level: RiskLevel = Field(
        default=RiskLevel.INFORMATIONAL,
        description="Assigned safety risk category"
    )
    idempotent: bool = Field(
        default=False,
        description="Flag indicating if tool operations can be safely retried"
    )
    timeout_seconds: float = Field(
        default=5.0,
        gt=0.0,
        description="Maximum execution time before timeout in seconds"
    )
    max_retries: int = Field(
        default=0,
        ge=0,
        le=3,
        description="Bounded retry attempts (0-3) for eligible idempotent operations"
    )
    required_scopes: List[str] = Field(
        default_factory=list,
        description="Permission scopes required to execute this tool"
    )

    @property
    def parameters(self) -> Dict[str, Any]:
        """Backward-compatibility property for input_requirements."""
        return self.input_requirements


class ApprovalRequest(BaseModel):
    """
    Schema 4: ApprovalRequest
    Formal human-in-the-loop approval record for consequential/sensitive actions.
    Bound to workflow_id, run_id, and step_id. Approvals are single-use.
    """
    model_config = ConfigDict(extra="forbid")

    approval_id: str = Field(
        default_factory=lambda: f"appr-{uuid.uuid4().hex[:8]}",
        description="Unique approval request identifier"
    )
    workflow_id: str = Field(..., min_length=1, description="Associated workflow plan ID")
    run_id: Optional[str] = Field(default=None, description="Per-run or plan-instance identifier")
    step_id: str = Field(..., min_length=1, description="Target step awaiting approval")
    tool_name: str = Field(..., min_length=1, description="Tool to be executed if approved")
    inputs: Dict[str, Any] = Field(default_factory=dict, description="Input parameters passed to the tool")
    reason: str = Field(..., description="Justification and risk explanation for requiring approval")
    risk_level: RiskLevel = Field(default=RiskLevel.SENSITIVE, description="Safety risk rating")
    status: ApprovalStatus = Field(default=ApprovalStatus.PENDING, description="Current approval status")
    decided_by: Optional[str] = Field(default=None, description="User or reviewer who made the approval decision")
    decision_details: Optional[str] = Field(default=None, description="Approver comment or rationale")
    is_consumed: bool = Field(default=False, description="Whether this approval has been consumed by execution")
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    resolved_at: Optional[str] = Field(default=None, description="Timestamp when decision was made")
    expires_at: Optional[str] = Field(default=None, description="ISO timestamp when approval request expires")

    @property
    def request_id(self) -> str:
        return self.approval_id

    @property
    def plan_id(self) -> str:
        return self.workflow_id

    @property
    def parameters(self) -> Dict[str, Any]:
        return self.inputs

    @property
    def resolution_comment(self) -> Optional[str]:
        return self.decision_details

    @property
    def approved_by(self) -> Optional[str]:
        return self.decided_by

    def approve(self, by: Optional[str] = None, comment: Optional[str] = None) -> None:
        """Record explicit approval decision."""
        if self.is_expired():
            self.expire()
            raise ApprovalExpiredError(f"Approval request '{self.approval_id}' has expired.")
        self.status = ApprovalStatus.APPROVED
        self.decided_by = by
        self.decision_details = comment
        self.resolved_at = datetime.now(timezone.utc).isoformat()

    def reject(self, by: Optional[str] = None, comment: Optional[str] = None) -> None:
        """Record explicit denial/rejection decision."""
        self.status = ApprovalStatus.REJECTED
        self.decided_by = by
        self.decision_details = comment
        self.resolved_at = datetime.now(timezone.utc).isoformat()

    def expire(self) -> None:
        """Record expiration of this approval request."""
        self.status = ApprovalStatus.EXPIRED
        self.resolved_at = datetime.now(timezone.utc).isoformat()

    def is_expired(self, current_time: Optional[datetime] = None) -> bool:
        """Check whether this approval request has passed its expiration timestamp."""
        if self.status == ApprovalStatus.EXPIRED:
            return True
        if not self.expires_at:
            return False
        now = current_time or datetime.now(timezone.utc)
        try:
            exp = datetime.fromisoformat(self.expires_at)
            return now > exp
        except Exception:
            return False

    def consume(self) -> None:
        """Mark this approval as consumed so it cannot authorize another execution."""
        self.is_consumed = True

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


class WorkflowStep(BaseModel):
    """
    Schema 2: WorkflowStep
    Atomic step specification within a workflow plan.
    Standard Pydantic model without custom positional __init__ to ensure strict validation.
    """
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(..., min_length=1, description="Unique identifier for the step")
    name: str = Field(..., min_length=1, description="Descriptive step title")
    tool_name: str = Field(..., min_length=1, description="Registered tool to execute")
    inputs: Dict[str, Any] = Field(default_factory=dict, description="Execution parameters for the tool")
    is_consequential: bool = Field(default=False, description="Flag indicating sensitive/consequential action")
    dependencies: List[str] = Field(default_factory=list, description="IDs of steps that must complete first")
    status: StepStatus = Field(default=StepStatus.PENDING, description="Current execution state")
    output: Optional[Any] = Field(default=None, description="Output returned upon successful execution")
    error: Optional[str] = Field(default=None, description="Error message if step execution fails")

    @model_validator(mode="before")
    @classmethod
    def map_parameters_to_inputs(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "parameters" in data and "inputs" not in data:
                data = dict(data)
                data["inputs"] = data.pop("parameters")
        return data

    @property
    def parameters(self) -> Dict[str, Any]:
        return self.inputs

    @parameters.setter
    def parameters(self, value: Dict[str, Any]) -> None:
        self.inputs = value

    def validate_step(self) -> None:
        """Verify step fields validity."""
        if not self.step_id or not self.step_id.strip():
            raise InvalidPlanError("Step must have a non-empty step_id.")
        if not self.name or not self.name.strip():
            raise InvalidPlanError(f"Step '{self.step_id}' must have a non-empty name.")
        if not self.tool_name or not self.tool_name.strip():
            raise InvalidPlanError(f"Step '{self.step_id}' must specify a valid tool_name.")

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


class WorkflowPlan(BaseModel):
    """
    Schema 1: WorkflowPlan
    Top-level workflow schema containing workflow_id, run_id, description, ordered steps, and metadata.
    """
    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(..., min_length=1, description="Unique workflow identifier")
    run_id: str = Field(
        default_factory=lambda: f"run-{uuid.uuid4().hex[:8]}",
        description="Unique per-plan-instance/run ID"
    )
    description: str = Field(default="", description="High-level goal or summary of the workflow")
    steps: List[WorkflowStep] = Field(..., min_length=1, description="Ordered sequence of execution steps")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Contextual workflow metadata")
    state: WorkflowState = Field(default=WorkflowState.DRAFT, description="Current workflow state")
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def __init__(self, **kwargs: Any):
        try:
            super().__init__(**kwargs)
        except ValidationError as e:
            for err in e.errors():
                msg = err.get("msg", "")
                if "Value error, " in msg:
                    raise InvalidPlanError(msg.replace("Value error, ", "")) from e
            raise

    @model_validator(mode="before")
    @classmethod
    def map_legacy_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "plan_id" in data and "workflow_id" not in data:
                data["workflow_id"] = data.pop("plan_id")
            if "title" in data and "description" not in data:
                data["description"] = data.pop("title")
        return data

    @property
    def plan_id(self) -> str:
        return self.workflow_id

    @property
    def title(self) -> str:
        return self.description

    @model_validator(mode="after")
    def validate_plan_integrity(self) -> "WorkflowPlan":
        """
        Validate plan structure:
        - Non-empty steps
        - Unique step IDs
        - Dependencies exist AND must appear earlier in the step list
        - No self-dependencies
        - No cyclic dependencies (topological DFS)
        """
        if not self.steps or len(self.steps) == 0:
            raise InvalidPlanError("WorkflowPlan must contain at least one step.")

        seen_step_ids = set()
        step_map = {step.step_id: step for step in self.steps}

        # Pass 1: Step validity, unique IDs, self-dependencies, and missing dependencies
        for idx, step in enumerate(self.steps):
            if not isinstance(step, WorkflowStep):
                raise InvalidPlanError(f"Step at index {idx} is not an instance of WorkflowStep.")
            step.validate_step()
            if step.step_id in seen_step_ids:
                raise InvalidPlanError(f"Duplicate step_id found: '{step.step_id}'. Step IDs must be unique.")
            seen_step_ids.add(step.step_id)

        for step in self.steps:
            for dep in step.dependencies:
                if dep == step.step_id:
                    raise InvalidPlanError(f"Step '{step.step_id}' cannot depend on itself.")
                if dep not in step_map:
                    raise InvalidPlanError(f"Step '{step.step_id}' references unknown dependency '{dep}'.")

        # Pass 2: Cycle detection before dependency ordering so cycles are reported clearly
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {step.step_id: WHITE for step in self.steps}
        path: List[str] = []

        def find_cycle(sid: str) -> Optional[str]:
            color[sid] = GRAY
            path.append(sid)
            for dep_id in step_map[sid].dependencies:
                if color[dep_id] == GRAY:
                    cycle_start = path.index(dep_id)
                    return " -> ".join(path[cycle_start:] + [dep_id])
                if color[dep_id] == WHITE:
                    found = find_cycle(dep_id)
                    if found:
                        return found
            path.pop()
            color[sid] = BLACK
            return None

        for step in self.steps:
            if color[step.step_id] == WHITE:
                cycle_path = find_cycle(step.step_id)
                if cycle_path:
                    raise InvalidPlanError(f"Cyclic dependency detected in workflow steps: {cycle_path}.")

        # Pass 3: Validate dependencies appear EARLIER in the step list
        ordered_seen: set[str] = set()
        for step in self.steps:
            for dep in step.dependencies:
                if dep not in ordered_seen:
                    raise InvalidPlanError(
                        f"Step '{step.step_id}' depends on '{dep}', but dependencies must appear earlier in the step list."
                    )
            ordered_seen.add(step.step_id)

        return self

    def validate(self) -> None:
        """Direct call to validate plan integrity."""
        self.validate_plan_integrity()

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


class AuditEvent(BaseModel):
    """
    Immutable audit record capturing execution, policy, and step-level lifecycle events.
    Contains no raw inputs, secrets, outputs, or tracebacks.
    """
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(
        default_factory=lambda: f"evt-{uuid.uuid4().hex[:12]}",
        description="Unique audit event identifier"
    )
    event_type: str = Field(..., description="Audit event identifier")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    workflow_id: str = Field(..., description="Associated workflow plan ID")
    run_id: Optional[str] = Field(default=None, description="Per-run or plan-instance identifier")
    step_id: Optional[str] = Field(default=None, description="Target step associated with event")
    tool_name: Optional[str] = Field(default=None, description="Tool invoked or checked")
    approval_id: Optional[str] = Field(default=None, description="Associated approval ID")
    actor: Optional[str] = Field(default=None, description="User, reviewer, or component triggering the event")
    attempt: Optional[int] = Field(default=None, description="Execution attempt number")
    idempotency_key: Optional[str] = Field(default=None, description="Deterministic step idempotency key")
    status: Optional[str] = Field(default=None, description="Step or workflow status at event time")
    correlation_id: Optional[str] = Field(default=None, description="Correlation ID (e.g. run_id or trace ID)")
    outcome: Optional[str] = Field(default=None, description="Safe summary outcome of the operation")


class IdempotencyStatus(str, Enum):
    """Execution state tracked per idempotency key."""
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class IdempotencyRecord(BaseModel):
    """Persistent execution state for a deterministic step idempotency key."""
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(..., min_length=1)
    workflow_id: str = Field(..., min_length=1)
    run_id: Optional[str] = Field(default=None)
    step_id: str = Field(..., min_length=1)
    status: IdempotencyStatus = Field(...)
    attempt: int = Field(default=1, ge=1)
    owner_id: Optional[str] = Field(default=None)
    lease_expires_at: Optional[str] = Field(default=None)
    output: Optional[Any] = Field(default=None)
    error: Optional[str] = Field(default=None)
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class WorkflowCheckpoint(BaseModel):
    """Atomic, versioned checkpoint snapshot for workflow pause/failure recovery."""
    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=1)
    checkpoint_id: str = Field(default_factory=lambda: f"ckpt-{uuid.uuid4().hex[:10]}")
    workflow_id: str = Field(..., min_length=1)
    run_id: Optional[str] = Field(default=None)
    state: WorkflowState = Field(...)
    plan: WorkflowPlan = Field(...)
    completed_step_ids: List[str] = Field(default_factory=list)
    failed_step_id: Optional[str] = Field(default=None)
    pending_step_ids: List[str] = Field(default_factory=list)
    step_outputs: Dict[str, Any] = Field(default_factory=dict)
    dependency_state: Dict[str, str] = Field(default_factory=dict)
    idempotency_keys: Dict[str, str] = Field(default_factory=dict)
    idempotency_records: Dict[str, IdempotencyRecord] = Field(default_factory=dict)
    audit_events: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ProgressEvent(BaseModel):
    """Structured workflow and step-level progress notification."""
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: f"prog-{uuid.uuid4().hex[:10]}")
    workflow_id: str = Field(..., min_length=1)
    run_id: Optional[str] = Field(default=None)
    step_id: Optional[str] = Field(default=None)
    event_type: str = Field(..., min_length=1)
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: str = Field(..., min_length=1)
    completed_steps: int = Field(default=0, ge=0)
    total_steps: int = Field(default=0, ge=0)
    progress_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    message: str = Field(default="")


class ProposedStep(BaseModel):
    """Structured proposed step within a ReasoningProposal (non-executing)."""
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    description: str = Field(default="")
    tool_name: str = Field(..., min_length=1)
    inputs: Dict[str, Any] = Field(default_factory=dict)
    dependencies: List[str] = Field(default_factory=list)
    required_scopes: List[str] = Field(default_factory=list)
    expected_output: str = Field(default="")
    is_consequential: bool = Field(default=False)
    risk_level: RiskLevel = Field(default=RiskLevel.INFORMATIONAL)


class ReasoningProposal(BaseModel):
    """
    Day 19: Structured reasoning proposal representing a validated, non-executing
    workflow plan awaiting human approval before execution.
    """
    model_config = ConfigDict(extra="forbid")

    proposal_id: str = Field(default_factory=lambda: f"prop-{uuid.uuid4().hex[:10]}")
    workflow_id: str = Field(..., min_length=1)
    session_id: Optional[str] = Field(default=None)
    title: str = Field(default="")
    description: str = Field(default="")
    steps: List[ProposedStep] = Field(..., min_length=1)
    dependencies: Dict[str, List[str]] = Field(default_factory=dict)
    required_tools: List[str] = Field(default_factory=list)
    required_scopes: List[str] = Field(default_factory=list)
    expected_outputs: Dict[str, str] = Field(default_factory=dict)
    risk_summary: Dict[str, Any] = Field(default_factory=dict)
    validation_passed: bool = Field(default=False)
    plan_hash: str = Field(default="")
    approval_id: Optional[str] = Field(default=None)
    approval_status: ApprovalStatus = Field(default=ApprovalStatus.PENDING)
    status: ProposalStatus = Field(default=ProposalStatus.PENDING)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    reasoning_trace: Optional[Dict[str, Any]] = Field(default=None)
    execution_result: Optional[Dict[str, Any]] = Field(default=None)

    def compute_plan_hash(self) -> str:
        """Compute deterministic SHA-256 hash of workflow_id and proposed steps."""
        payload = {
            "workflow_id": self.workflow_id,
            "steps": [
                {
                    "step_id": s.step_id,
                    "tool_name": s.tool_name,
                    "inputs": s.inputs,
                    "dependencies": s.dependencies,
                    "is_consequential": s.is_consequential,
                }
                for s in self.steps
            ],
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_workflow_plan(self) -> WorkflowPlan:
        """Convert this proposal into an executable WorkflowPlan."""
        return WorkflowPlan(
            workflow_id=self.workflow_id,
            description=self.description or self.title,
            steps=[
                WorkflowStep(
                    step_id=s.step_id,
                    name=s.name,
                    tool_name=s.tool_name,
                    inputs=dict(s.inputs),
                    is_consequential=s.is_consequential,
                    dependencies=list(s.dependencies),
                )
                for s in self.steps
            ],
        )


# Compatibility alias for canonical proposal model
WorkflowProposal = ReasoningProposal


class WorkflowResult(BaseModel):
    """
    Schema 5: WorkflowResult
    Standardized execution summary and audit trace.
    """
    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(..., min_length=1, description="Associated workflow plan ID")
    final_state: WorkflowState = Field(..., description="Final or current state of the workflow")
    step_outputs: Dict[str, Any] = Field(default_factory=dict, description="Outputs produced by executed steps")
    executed_step_ids: List[str] = Field(default_factory=list, description="IDs of successfully executed steps")
    approval_requests: List[ApprovalRequest] = Field(
        default_factory=list, description="Audit log of approval requests generated"
    )
    audit_log: List[Dict[str, Any]] = Field(
        default_factory=list, description="Safe immutable audit trace of execution and policy events"
    )
    error: Optional[str] = Field(default=None, description="Top-level error message if workflow failed")
    start_time: Optional[str] = Field(default=None, description="Execution start timestamp")
    end_time: Optional[str] = Field(default=None, description="Execution completion timestamp")
    summary: str = Field(default="", description="Human-readable summary of the execution")

    @model_validator(mode="before")
    @classmethod
    def map_legacy_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            if "plan_id" in data and "workflow_id" not in data:
                data["workflow_id"] = data.pop("plan_id")
        return data

    @property
    def plan_id(self) -> str:
        return self.workflow_id

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


# Compatibility alias for canonical proposal model
WorkflowProposal = ReasoningProposal
