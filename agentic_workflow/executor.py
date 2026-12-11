"""
Workflow Executor for the Agentic Workflow Engine (W4).

Architecture & Policy Invariants:
1. Accepts a WorkflowPlan.
2. Validates plan structure, tool allow-list, argument requirements, and permission scopes up front.
3. Rejects invalid plans before execution with structured validation errors.
4. Enforces Human-in-the-Loop Safety Gate: consequential actions default to awaiting_approval.
5. Approvals feature configurable expiry (TTL), single-use token consumption, and immutability.
6. Execution timeouts: per-step timeouts enforced via thread execution with immediate cancellation.
7. Bounded retries: only eligible idempotent operations are retried up to max_retries (capped at 3).
8. Cancellation: allows cancelling running or pending workflows, stopping subsequent steps cleanly.
9. Audit trail: maintains safe, structured audit logs for all events without sensitive data leaks.
"""

from __future__ import annotations

import concurrent.futures
from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any, Callable, Dict, List, Optional
import uuid

from agentic_workflow.approval_policy import (
    ApprovalAlreadyResolvedError,
    ApprovalManager,
    ApprovalNotFoundError,
)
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
    UnknownToolError,
    WorkflowCancelledError,
    WorkflowPlan,
    WorkflowResult,
    WorkflowState,
    WorkflowStep,
)
from agentic_workflow.process_runner import run_tool_isolated
from agentic_workflow.state_machine import InvalidStateTransitionError, WorkflowStateMachine
from agentic_workflow.tools import InvalidArgumentsError, ToolExecutionError, ToolRegistry
from agentic_workflow.validator import PlanValidator


class CancellationToken:
    """
    Thread-safe cancellation token for halting workflow execution.
    """

    def __init__(self):
        self._event = threading.Event()

    def cancel(self) -> None:
        """Signal cancellation."""
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        """Check if cancellation has been signalled."""
        return self._event.is_set()

    def reset(self) -> None:
        """Reset the cancellation signal."""
        self._event.clear()


class StepExecutionRecord:
    """Detailed record of a single step's execution attempt(s)."""

    def __init__(self, step_id: str, tool_name: str):
        self.step_id = step_id
        self.tool_name = tool_name
        self.attempts: int = 0
        self.succeeded: bool = False
        self.timed_out: bool = False
        self.cancelled: bool = False
        self.output: Any = None
        self.last_error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "tool_name": self.tool_name,
            "attempts": self.attempts,
            "succeeded": self.succeeded,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "output": self.output,
            "last_error": self.last_error,
        }


class WorkflowExecutor:
    """
    Canonical safe, policy-enforcing workflow engine executor.
    Supports plan validation, tool allow-listing, approval expiry,
    per-tool timeouts, bounded retries, and cancellation.
    """

    def __init__(
        self,
        tool_registry: Optional[ToolRegistry] = None,
        default_approval_ttl_seconds: int = 300,
        step_timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        retry_delay_seconds: float = 0.0,
        approval_manager: Optional[ApprovalManager] = None,
    ):
        self.tool_registry = tool_registry or ToolRegistry()
        self.default_approval_ttl_seconds = default_approval_ttl_seconds
        self.step_timeout_seconds = step_timeout_seconds
        self.max_retries = min(max_retries, 3) if max_retries is not None else None
        self.retry_delay_seconds = retry_delay_seconds
        self.approval_manager = approval_manager or ApprovalManager(
            default_ttl_seconds=default_approval_ttl_seconds
        )
        self._validator = PlanValidator(registry=self.tool_registry)
        self._execution_records: Dict[str, StepExecutionRecord] = {}
        self.audit_events: List[Dict[str, Any]] = []

    @property
    def approval_requests(self) -> Dict[str, ApprovalRequest]:
        return self.approval_manager._requests

    @approval_requests.setter
    def approval_requests(self, value: Dict[str, ApprovalRequest]) -> None:
        self.approval_manager._requests = value

    @property
    def consumed_approval_ids(self) -> set[str]:
        return self.approval_manager._consumed_ids

    @consumed_approval_ids.setter
    def consumed_approval_ids(self, value: set[str]) -> None:
        self.approval_manager._consumed_ids = value

    def reset(self, preserve_consumed: bool = False) -> None:
        """Clear tracked approval requests, audit events, and execution state."""
        self.approval_manager.clear(preserve_consumed=preserve_consumed)
        self._execution_records.clear()
        self.audit_events.clear()

    def get_execution_records(self) -> Dict[str, Dict[str, Any]]:
        """Return all step execution records as dicts."""
        return {sid: rec.to_dict() for sid, rec in self._execution_records.items()}

    # ------------------------------------------------------------------
    # Audit Logging (Safe, No Raw Data / Secrets / Tracebacks)
    # ------------------------------------------------------------------

    def _record_audit_event(
        self,
        event_type: str,
        workflow_id: str,
        run_id: Optional[str] = None,
        step_id: Optional[str] = None,
        tool_name: Optional[str] = None,
        approval_id: Optional[str] = None,
        actor: Optional[str] = None,
        outcome: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record an immutable, privacy-safe audit event."""
        event = AuditEvent(
            event_type=event_type,
            workflow_id=workflow_id,
            run_id=run_id,
            step_id=step_id,
            tool_name=tool_name,
            approval_id=approval_id,
            actor=actor,
            outcome=outcome,
        )
        data = event.model_dump()
        self.audit_events.append(data)
        return data

    # ------------------------------------------------------------------
    # Plan & Policy Validation
    # ------------------------------------------------------------------

    def validate_plan(
        self,
        plan: WorkflowPlan,
        granted_scopes: Optional[List[str]] = None,
    ) -> None:
        """
        Validate plan structure, tool allow-listing, argument schema, and scopes.

        Raises:
            PlanValidationError, UnknownToolError, ToolArgumentError, or PermissionScopeError
        """
        # 1. Structural integrity (duplicate IDs, dependencies, cycles)
        plan.validate_plan_integrity()

        # 2. Tool allow-list and argument validation for each step
        for step in plan.steps:
            if not self.tool_registry.is_registered(step.tool_name):
                self._record_audit_event(
                    event_type="validation_rejected",
                    workflow_id=plan.workflow_id,
                    run_id=plan.run_id,
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    outcome=f"Unknown tool '{step.tool_name}' rejected",
                )
                raise UnknownToolError(
                    f"Unknown tool rejected: Step '{step.step_id}' references unrecognized "
                    f"or unauthorized tool '{step.tool_name}'."
                )

            # Tool argument validation
            try:
                self.tool_registry.validate_arguments(step.tool_name, step.inputs)
            except (InvalidArgumentsError, ToolExecutionError) as exc:
                self._record_audit_event(
                    event_type="validation_rejected",
                    workflow_id=plan.workflow_id,
                    run_id=plan.run_id,
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    outcome=f"Invalid arguments: {exc}",
                )
                raise ToolArgumentError(
                    f"Step '{step.step_id}' argument validation failed: {exc}"
                ) from exc

            # Permission scopes check (deny by default when no scopes are granted)
            spec = self.tool_registry.get_spec(step.tool_name)
            effective_scopes = set(granted_scopes) if granted_scopes is not None else set()
            if spec and spec.required_scopes:
                for scope in spec.required_scopes:
                    if scope not in effective_scopes:
                        self._record_audit_event(
                            event_type="scope_denied",
                            workflow_id=plan.workflow_id,
                            run_id=plan.run_id,
                            step_id=step.step_id,
                            tool_name=step.tool_name,
                            outcome=f"Missing required permission scope '{scope}'",
                        )
                        raise PermissionScopeError(
                            f"Permission scope error: Step '{step.step_id}' requires scope '{scope}', "
                            f"which is not present in granted scopes: {sorted(effective_scopes)}."
                        )

    def _validate_plan_tools(self, plan: WorkflowPlan) -> None:
        """Backward-compatibility helper: verify tool registration."""
        for step in plan.steps:
            if not self.tool_registry.is_registered(step.tool_name):
                raise InvalidPlanError(
                    f"Unknown tool rejected: Step '{step.step_id}' references unrecognized "
                    f"or unauthorized tool '{step.tool_name}'."
                )

    # ------------------------------------------------------------------
    # Step Risk & Consequential Classification
    # ------------------------------------------------------------------

    def is_step_consequential(self, step: WorkflowStep) -> bool:
        """Determine if step is consequential by flag or tool spec."""
        if getattr(step, "is_consequential", False):
            return True
        spec = self.tool_registry.get_spec(step.tool_name)
        return bool(spec and spec.is_consequential)

    def get_step_risk_level(self, step: WorkflowStep) -> RiskLevel:
        """Determine the safety risk level for a step."""
        spec = self.tool_registry.get_spec(step.tool_name)
        if spec:
            return spec.risk_level
        return RiskLevel.SENSITIVE if getattr(step, "is_consequential", False) else RiskLevel.INFORMATIONAL

    # ------------------------------------------------------------------
    # Approval & Expiry Management
    # ------------------------------------------------------------------

    def create_approval_request(
        self,
        plan: WorkflowPlan,
        step: WorkflowStep,
        ttl_seconds: Optional[int] = None,
    ) -> ApprovalRequest:
        """Generate and track a formal approval request with configurable expiry."""
        wid = plan.workflow_id
        run_id = getattr(plan, "run_id", None)

        # Check if an unconsumed pending request already exists for this exact run
        for req in reversed(list(self.approval_requests.values())):
            if (
                req.workflow_id == wid
                and req.step_id == step.step_id
                and (run_id is None or req.run_id == run_id)
                and req.status == ApprovalStatus.PENDING
                and not req.is_expired()
            ):
                return req

        ttl = ttl_seconds if ttl_seconds is not None else self.default_approval_ttl_seconds
        risk = self.get_step_risk_level(step)

        request = self.approval_manager.create_request(
            workflow_id=wid,
            step_id=step.step_id,
            tool_name=step.tool_name,
            inputs=step.inputs,
            reason=f"Action '{step.name}' using tool '{step.tool_name}' is classified as consequential ({risk.value}).",
            risk_level=risk,
            run_id=run_id,
            ttl_seconds=ttl,
        )

        self._record_audit_event(
            event_type="approval_requested",
            workflow_id=wid,
            run_id=run_id,
            step_id=step.step_id,
            tool_name=step.tool_name,
            approval_id=request.approval_id,
            outcome=f"Approval request created with TTL={ttl}s",
        )
        return request

    def approve_request(
        self,
        request_id: str,
        by: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> ApprovalRequest:
        """Approve a pending approval request; rejects if expired."""
        try:
            req = self.approval_manager.approve(request_id, by=by, comment=comment)
        except ApprovalNotFoundError as exc:
            raise KeyError(f"Approval request '{request_id}' not found.") from exc
        except ApprovalAlreadyResolvedError as exc:
            raise ValueError(str(exc)) from exc
        except ApprovalExpiredError:
            req = self.approval_manager.get_request(request_id)
            if req is not None:
                self._record_audit_event(
                    event_type="expired",
                    workflow_id=req.workflow_id,
                    run_id=req.run_id,
                    step_id=req.step_id,
                    tool_name=req.tool_name,
                    approval_id=req.approval_id,
                    actor=by,
                    outcome="Approval attempt rejected because request expired",
                )
            raise

        self._record_audit_event(
            event_type="approved",
            workflow_id=req.workflow_id,
            run_id=req.run_id,
            step_id=req.step_id,
            tool_name=req.tool_name,
            approval_id=req.approval_id,
            actor=by,
            outcome=f"Approval granted by {by or 'unknown'}",
        )
        return req

    def reject_request(
        self,
        request_id: str,
        by: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> ApprovalRequest:
        """Deny/reject a pending approval request."""
        try:
            req = self.approval_manager.reject(request_id, by=by, comment=comment)
        except ApprovalNotFoundError as exc:
            raise KeyError(f"Approval request '{request_id}' not found.") from exc
        except ApprovalAlreadyResolvedError as exc:
            raise ValueError(str(exc)) from exc

        self._record_audit_event(
            event_type="rejected",
            workflow_id=req.workflow_id,
            run_id=req.run_id,
            step_id=req.step_id,
            tool_name=req.tool_name,
            approval_id=req.approval_id,
            actor=by,
            outcome=f"Approval rejected by {by or 'unknown'}",
        )
        return req

    def get_approval_request_for_step(
        self,
        workflow_id: str,
        step_id: str,
        run_id: Optional[str] = None,
    ) -> Optional[ApprovalRequest]:
        """Find the MOST RECENT approval request for a step, matching run_id."""
        for req in reversed(list(self.approval_requests.values())):
            if req.workflow_id == workflow_id and req.step_id == step_id:
                if run_id is None or req.run_id == run_id:
                    return req
        return None

    # ------------------------------------------------------------------
    # Step Execution with Timeouts and Bounded Retries
    # ------------------------------------------------------------------

    def _execute_tool_with_timeout_and_retries(
        self,
        step: WorkflowStep,
        plan: WorkflowPlan,
        cancellation_token: Optional[CancellationToken],
        step_timeout_seconds: Optional[float],
    ) -> Any:
        """
        Execute tool within timeout and bounded retry policy.
        Only retries idempotent tools; non-idempotent operations run at most once.
        """
        spec = self.tool_registry.get_spec(step.tool_name)
        is_idempotent = bool(spec and spec.idempotent)

        if step_timeout_seconds is not None:
            timeout = step_timeout_seconds
        elif self.step_timeout_seconds is not None:
            timeout = min(spec.timeout_seconds, self.step_timeout_seconds) if (spec and spec.timeout_seconds) else self.step_timeout_seconds
        elif spec and spec.timeout_seconds:
            timeout = spec.timeout_seconds
        else:
            timeout = 30.0

        if not is_idempotent:
            max_attempts = 1
        else:
            spec_retries = min(spec.max_retries, 3) if spec else 3
            effective_retries = min(spec_retries, self.max_retries) if self.max_retries is not None else spec_retries
            max_attempts = 1 + effective_retries

        record = StepExecutionRecord(step_id=step.step_id, tool_name=step.tool_name)
        self._execution_records[step.step_id] = record
        last_error: Optional[Exception] = None

        for attempt in range(1, max_attempts + 1):
            if cancellation_token and cancellation_token.is_cancelled:
                record.cancelled = True
                record.last_error = f"Execution cancelled before attempt {attempt}."
                self._record_audit_event(
                    event_type="cancelled",
                    workflow_id=plan.workflow_id,
                    run_id=plan.run_id,
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    outcome=f"Execution cancelled before attempt {attempt}",
                )
                raise WorkflowCancelledError(f"Workflow execution cancelled before attempt {attempt}.")

            record.attempts = attempt
            self._record_audit_event(
                event_type="step_started",
                workflow_id=plan.workflow_id,
                run_id=plan.run_id,
                step_id=step.step_id,
                tool_name=step.tool_name,
                outcome=f"Attempt {attempt}/{max_attempts}",
            )

            # Execute tool in isolated process/runner for strict timeout & cancellation termination
            try:
                result = run_tool_isolated(
                    registry=self.tool_registry,
                    tool_name=step.tool_name,
                    inputs=step.inputs,
                    timeout_seconds=timeout,
                    cancellation_token=cancellation_token,
                )
                record.succeeded = True
                record.output = result
                self._record_audit_event(
                    event_type="step_completed",
                    workflow_id=plan.workflow_id,
                    run_id=plan.run_id,
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    outcome=f"Step succeeded on attempt {attempt}",
                )
                return result
            except WorkflowCancelledError as exc:
                record.cancelled = True
                record.last_error = str(exc)
                self._record_audit_event(
                    event_type="cancelled",
                    workflow_id=plan.workflow_id,
                    run_id=plan.run_id,
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    outcome=f"Execution cancelled during attempt {attempt}",
                )
                raise exc
            except ExecutionTimeoutError as exc:
                record.timed_out = True
                record.last_error = str(exc)
                self._record_audit_event(
                    event_type="step_timeout",
                    workflow_id=plan.workflow_id,
                    run_id=plan.run_id,
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    outcome=f"Execution exceeded timeout limit of {timeout}s",
                )
                # Timeouts are considered non-retryable fatal step failures
                raise exc
            except Exception as exc:
                last_error = exc
                record.last_error = str(exc)
                if attempt < max_attempts and is_idempotent:
                    self._record_audit_event(
                        event_type="step_retry",
                        workflow_id=plan.workflow_id,
                        run_id=plan.run_id,
                        step_id=step.step_id,
                        tool_name=step.tool_name,
                        outcome=f"Transient failure on attempt {attempt}: retrying",
                    )
                    if self.retry_delay_seconds > 0:
                        if cancellation_token is not None:
                            if cancellation_token._event.wait(timeout=self.retry_delay_seconds):
                                record.cancelled = True
                                record.last_error = "Execution cancelled during retry wait."
                                self._record_audit_event(
                                    event_type="cancelled",
                                    workflow_id=plan.workflow_id,
                                    run_id=plan.run_id,
                                    step_id=step.step_id,
                                    tool_name=step.tool_name,
                                    outcome=f"Execution cancelled during retry wait after attempt {attempt}",
                                )
                                raise WorkflowCancelledError(
                                    f"Workflow execution cancelled during retry wait after attempt {attempt}."
                                )
                        else:
                            time.sleep(self.retry_delay_seconds)
                    continue
                else:
                    self._record_audit_event(
                        event_type="step_failed",
                        workflow_id=plan.workflow_id,
                        run_id=plan.run_id,
                        step_id=step.step_id,
                        tool_name=step.tool_name,
                        outcome=f"Step failed after {attempt} attempt(s): {exc}",
                    )
                    raise exc

        raise last_error or ToolExecutionError(f"Step '{step.step_id}' failed execution.")

    # ------------------------------------------------------------------
    # Cancellation API
    # ------------------------------------------------------------------

    def cancel(
        self,
        plan: WorkflowPlan,
        sm: Optional[WorkflowStateMachine] = None,
        reason: str = "Workflow cancelled by user or safety policy.",
    ) -> WorkflowResult:
        """Cancel an in-flight or pending workflow plan."""
        state_machine = sm or WorkflowStateMachine(initial_state=plan.state)

        # Mark any remaining uncompleted steps as CANCELLED
        for s in plan.steps:
            if s.status in (StepStatus.PENDING, StepStatus.AWAITING_APPROVAL, StepStatus.RUNNING):
                s.status = StepStatus.CANCELLED

        # Invalidate any pending approval requests so they cannot be reused
        for req in self.approval_requests.values():
            if req.workflow_id == plan.workflow_id and req.status == ApprovalStatus.PENDING:
                req.status = ApprovalStatus.REJECTED
                req.decision_details = "Cancelled by workflow abort"
                req.resolved_at = datetime.now(timezone.utc).isoformat()

        if not state_machine.is_terminal():
            state_machine.transition_to(WorkflowState.CANCELLED, reason=reason)
        plan.state = state_machine.current_state

        self._record_audit_event(
            event_type="cancelled",
            workflow_id=plan.workflow_id,
            run_id=plan.run_id,
            outcome=reason,
        )

        return self._build_result(
            plan=plan,
            state_machine=state_machine,
            executed_step_ids=[s.step_id for s in plan.steps if s.status == StepStatus.COMPLETED],
            step_outputs={s.step_id: s.output for s in plan.steps if s.status == StepStatus.COMPLETED},
            start_time=datetime.now(timezone.utc).isoformat(),
            summary=f"Workflow cancelled: {reason}",
        )

    # ------------------------------------------------------------------
    # Main Execution Loop
    # ------------------------------------------------------------------

    def execute(
        self,
        plan: WorkflowPlan,
        sm: Optional[WorkflowStateMachine] = None,
        granted_scopes: Optional[List[str]] = None,
        cancellation_token: Optional[CancellationToken] = None,
        step_timeout_seconds: Optional[float] = None,
    ) -> WorkflowResult:
        """
        Execute or resume execution of a WorkflowPlan.
        Enforces plan validation, tool allow-lists, approval gates, timeouts,
        retries, and cancellation.
        """
        # Upfront structural integrity, tool allow-list, argument schema, and scope validation
        self.validate_plan(plan, granted_scopes=granted_scopes)

        state_machine = sm or WorkflowStateMachine(initial_state=plan.state)

        # Invariant: Terminal workflows cannot restart or transition
        if state_machine.is_terminal():
            raise InvalidStateTransitionError(
                from_state=state_machine.current_state,
                to_state=WorkflowState.RUNNING,
                reason=f"Cannot execute workflow in terminal state '{state_machine.current_state.value}'. "
                       f"Completed workflows cannot restart without a valid reset or new plan."
            )

        start_time = datetime.now(timezone.utc).isoformat()
        executed_step_ids: List[str] = []
        step_outputs: Dict[str, Any] = {}

        # Collect already executed steps if resuming
        for s in plan.steps:
            if s.status == StepStatus.COMPLETED:
                executed_step_ids.append(s.step_id)
                step_outputs[s.step_id] = s.output

        # Check early cancellation
        if cancellation_token and cancellation_token.is_cancelled:
            return self.cancel(plan, state_machine, reason="Pre-execution cancellation requested.")

        # State dispatch: Starting from DRAFT
        if state_machine.current_state == WorkflowState.DRAFT:
            first_pending = next((s for s in plan.steps if s.status == StepStatus.PENDING), None)
            if first_pending and self.is_step_consequential(first_pending):
                req = self.get_approval_request_for_step(plan.workflow_id, first_pending.step_id, run_id=plan.run_id)
                if req and req.status == ApprovalStatus.REJECTED:
                    self._record_audit_event(
                        event_type="execution_blocked",
                        workflow_id=plan.workflow_id,
                        run_id=plan.run_id,
                        step_id=first_pending.step_id,
                        tool_name=first_pending.tool_name,
                        approval_id=req.approval_id,
                        actor=req.decided_by,
                        outcome="Execution blocked: approval rejected",
                    )
                    first_pending.status = StepStatus.CANCELLED
                    state_machine.transition_to(
                        WorkflowState.CANCELLED,
                        reason=f"Approval denied for step '{first_pending.step_id}'.",
                    )
                    plan.state = state_machine.current_state
                    return self._build_result(
                        plan, state_machine, executed_step_ids, step_outputs, start_time,
                        summary=f"Workflow cancelled: Approval denied for step '{first_pending.step_id}'.",
                    )
                if req and (req.status == ApprovalStatus.EXPIRED or req.is_expired()):
                    req.expire()
                    self._record_audit_event(
                        event_type="execution_blocked",
                        workflow_id=plan.workflow_id,
                        run_id=plan.run_id,
                        step_id=first_pending.step_id,
                        tool_name=first_pending.tool_name,
                        approval_id=req.approval_id,
                        outcome="Execution blocked: approval expired",
                    )
                    first_pending.status = StepStatus.CANCELLED
                    first_pending.error = f"Approval '{req.approval_id}' for step '{first_pending.step_id}' has expired."
                    state_machine.transition_to(
                        WorkflowState.CANCELLED,
                        reason=first_pending.error,
                    )
                    plan.state = state_machine.current_state
                    return self._build_result(
                        plan, state_machine, executed_step_ids, step_outputs, start_time,
                        error=first_pending.error,
                        summary=f"Workflow cancelled: {first_pending.error}",
                    )
                if not req or req.status != ApprovalStatus.APPROVED or req.is_consumed:
                    self.create_approval_request(plan, first_pending)
                    first_pending.status = StepStatus.AWAITING_APPROVAL
                    state_machine.transition_to(
                        WorkflowState.AWAITING_APPROVAL,
                        reason=f"Step '{first_pending.step_id}' is consequential and defaults to awaiting approval."
                    )
                    plan.state = state_machine.current_state
                    return self._build_result(plan, state_machine, executed_step_ids, step_outputs, start_time)

            state_machine.transition_to(WorkflowState.RUNNING, reason="Starting plan execution.")
            plan.state = state_machine.current_state

        # State dispatch: Resuming from PAUSED
        elif state_machine.current_state == WorkflowState.PAUSED:
            state_machine.transition_to(WorkflowState.RUNNING, reason="Resuming paused workflow.")
            plan.state = state_machine.current_state

        # State dispatch: Resuming from AWAITING_APPROVAL
        elif state_machine.current_state == WorkflowState.AWAITING_APPROVAL:
            pending_step = next(
                (s for s in plan.steps if s.status == StepStatus.AWAITING_APPROVAL), None
            )
            if pending_step:
                req = self.get_approval_request_for_step(plan.workflow_id, pending_step.step_id, run_id=plan.run_id)
                if not req or req.status == ApprovalStatus.PENDING:
                    # Check expiry while pending
                    if req and self.approval_manager.is_expired(req.approval_id):
                        req.expire()
                        self._record_audit_event(
                            event_type="execution_blocked",
                            workflow_id=plan.workflow_id,
                            run_id=plan.run_id,
                            step_id=pending_step.step_id,
                            tool_name=pending_step.tool_name,
                            approval_id=req.approval_id,
                            outcome="Execution blocked: approval expired",
                        )
                        pending_step.status = StepStatus.CANCELLED
                        pending_step.error = f"Approval for step '{pending_step.step_id}' expired."
                        state_machine.transition_to(
                            WorkflowState.CANCELLED,
                            reason=f"Approval request '{req.approval_id}' expired."
                        )
                        plan.state = state_machine.current_state
                        return self._build_result(
                            plan, state_machine, executed_step_ids, step_outputs, start_time,
                            summary=f"Workflow cancelled: approval request expired for step '{pending_step.step_id}'."
                        )
                    # Still awaiting approval; stay blocked
                    return self._build_result(plan, state_machine, executed_step_ids, step_outputs, start_time)

                elif req.status == ApprovalStatus.EXPIRED or self.approval_manager.is_expired(req.approval_id):
                    req.expire()
                    self._record_audit_event(
                        event_type="execution_blocked",
                        workflow_id=plan.workflow_id,
                        run_id=plan.run_id,
                        step_id=pending_step.step_id,
                        tool_name=pending_step.tool_name,
                        approval_id=req.approval_id,
                        outcome="Execution blocked: approval expired",
                    )
                    pending_step.status = StepStatus.CANCELLED
                    pending_step.error = f"Approval '{req.approval_id}' for step '{pending_step.step_id}' has expired."
                    state_machine.transition_to(
                        WorkflowState.CANCELLED,
                        reason=pending_step.error,
                    )
                    plan.state = state_machine.current_state
                    return self._build_result(
                        plan, state_machine, executed_step_ids, step_outputs, start_time,
                        error=pending_step.error,
                        summary=f"Workflow cancelled: {pending_step.error}",
                    )

                elif req.status == ApprovalStatus.REJECTED:
                    self._record_audit_event(
                        event_type="execution_blocked",
                        workflow_id=plan.workflow_id,
                        run_id=plan.run_id,
                        step_id=pending_step.step_id,
                        tool_name=pending_step.tool_name,
                        approval_id=req.approval_id,
                        actor=req.decided_by,
                        outcome="Execution blocked: approval rejected",
                    )
                    pending_step.status = StepStatus.CANCELLED
                    state_machine.transition_to(
                        WorkflowState.CANCELLED,
                        reason=f"Approval denied for step '{pending_step.step_id}'."
                    )
                    plan.state = state_machine.current_state
                    return self._build_result(
                        plan, state_machine, executed_step_ids, step_outputs, start_time,
                        summary=f"Workflow cancelled: Approval denied for step '{pending_step.step_id}'."
                    )

                elif req.status == ApprovalStatus.APPROVED:
                    if req.is_consumed or req.approval_id in self.consumed_approval_ids:
                        # Consumed approval cannot authorize execution
                        req.is_consumed = True
                        self.create_approval_request(plan, pending_step)
                        return self._build_result(plan, state_machine, executed_step_ids, step_outputs, start_time)
                    # Approved and valid: resume execution
                    state_machine.transition_to(
                        WorkflowState.RUNNING,
                        reason=f"Approval granted for step '{pending_step.step_id}'."
                    )
                    plan.state = state_machine.current_state
                    pending_step.status = StepStatus.PENDING

        # Execution loop: executes while in RUNNING state
        if state_machine.current_state == WorkflowState.RUNNING:
            step_map = {s.step_id: s for s in plan.steps}

            for step in plan.steps:
                if step.status == StepStatus.COMPLETED:
                    continue

                # Check cancellation before step execution
                if cancellation_token and cancellation_token.is_cancelled:
                    return self.cancel(plan, state_machine, reason=f"Cancelled before step '{step.step_id}'.")

                # Verify all dependencies completed successfully
                for dep_id in step.dependencies:
                    dep_step = step_map.get(dep_id)
                    if not dep_step or dep_step.status != StepStatus.COMPLETED:
                        step.status = StepStatus.FAILED
                        step.error = f"Dependency '{dep_id}' was not completed."
                        state_machine.transition_to(
                            WorkflowState.FAILED,
                            reason=f"Dependency '{dep_id}' failed for step '{step.step_id}'."
                        )
                        plan.state = state_machine.current_state
                        return self._build_result(
                            plan, state_machine, executed_step_ids, step_outputs, start_time,
                            error=step.error
                        )

                # Consequential gating check: MUST be approved, unexpired, and unconsumed
                req = None
                if self.is_step_consequential(step):
                    req = self.get_approval_request_for_step(plan.workflow_id, step.step_id, run_id=plan.run_id)
                    if req and req.status == ApprovalStatus.REJECTED:
                        self._record_audit_event(
                            event_type="execution_blocked",
                            workflow_id=plan.workflow_id,
                            run_id=plan.run_id,
                            step_id=step.step_id,
                            tool_name=step.tool_name,
                            approval_id=req.approval_id,
                            actor=req.decided_by,
                            outcome="Execution blocked: approval rejected",
                        )
                        step.status = StepStatus.CANCELLED
                        state_machine.transition_to(
                            WorkflowState.CANCELLED,
                            reason=f"Approval denied for step '{step.step_id}'."
                        )
                        plan.state = state_machine.current_state
                        return self._build_result(
                            plan, state_machine, executed_step_ids, step_outputs, start_time,
                            summary=f"Workflow cancelled: Approval denied for step '{step.step_id}'."
                        )
                    if req and (req.status == ApprovalStatus.EXPIRED or self.approval_manager.is_expired(req.approval_id)):
                        req.expire()
                        self._record_audit_event(
                            event_type="execution_blocked",
                            workflow_id=plan.workflow_id,
                            run_id=plan.run_id,
                            step_id=step.step_id,
                            tool_name=step.tool_name,
                            approval_id=req.approval_id,
                            outcome="Execution blocked: approval expired",
                        )
                        step.status = StepStatus.CANCELLED
                        step.error = f"Approval '{req.approval_id}' for step '{step.step_id}' has expired."
                        state_machine.transition_to(
                            WorkflowState.CANCELLED,
                            reason=step.error,
                        )
                        plan.state = state_machine.current_state
                        return self._build_result(
                            plan, state_machine, executed_step_ids, step_outputs, start_time,
                            error=step.error,
                            summary=f"Workflow cancelled: {step.error}",
                        )
                    if not req or req.status != ApprovalStatus.APPROVED or req.is_consumed or req.approval_id in self.consumed_approval_ids:
                        # Halt and request approval
                        self.create_approval_request(plan, step)
                        step.status = StepStatus.AWAITING_APPROVAL
                        state_machine.transition_to(
                            WorkflowState.AWAITING_APPROVAL,
                            reason=f"Step '{step.step_id}' is consequential and requires explicit approval."
                        )
                        plan.state = state_machine.current_state
                        return self._build_result(
                            plan, state_machine, executed_step_ids, step_outputs, start_time,
                            summary=f"Execution paused at step '{step.step_id}' awaiting approval."
                        )

                # Execute permitted mock tool with timeout and retry policy
                step.status = StepStatus.RUNNING
                try:
                    tool_output = self._execute_tool_with_timeout_and_retries(
                        step=step,
                        plan=plan,
                        cancellation_token=cancellation_token,
                        step_timeout_seconds=step_timeout_seconds,
                    )
                    step.output = tool_output
                    step.status = StepStatus.COMPLETED
                    if req and req.status == ApprovalStatus.APPROVED:
                        self.approval_manager.consume(req.approval_id)
                    executed_step_ids.append(step.step_id)
                    step_outputs[step.step_id] = tool_output
                except WorkflowCancelledError as exc:
                    return self.cancel(plan, state_machine, reason=str(exc))
                except ExecutionTimeoutError as exc:
                    step.status = StepStatus.FAILED
                    step.error = str(exc)
                    state_machine.transition_to(
                        WorkflowState.FAILED,
                        reason=f"Step '{step.step_id}' timed out: {exc}"
                    )
                    plan.state = state_machine.current_state
                    return self._build_result(
                        plan, state_machine, executed_step_ids, step_outputs, start_time,
                        error=f"Step '{step.step_id}' execution timed out: {exc}"
                    )
                except Exception as exc:
                    step.status = StepStatus.FAILED
                    step.error = str(exc)
                    state_machine.transition_to(
                        WorkflowState.FAILED,
                        reason=f"Step '{step.step_id}' failed with error: {exc}"
                    )
                    plan.state = state_machine.current_state
                    return self._build_result(
                        plan, state_machine, executed_step_ids, step_outputs, start_time,
                        error=f"Step '{step.step_id}' execution failed: {exc}"
                    )

            # Check if all steps completed
            if all(s.status == StepStatus.COMPLETED for s in plan.steps):
                state_machine.transition_to(
                    WorkflowState.SUCCEEDED,
                    reason="All workflow steps executed successfully."
                )
                plan.state = state_machine.current_state

        return self._build_result(
            plan, state_machine, executed_step_ids, step_outputs, start_time,
            summary="Workflow completed successfully." if state_machine.current_state == WorkflowState.SUCCEEDED else ""
        )

    def pause(self, plan: WorkflowPlan, sm: Optional[WorkflowStateMachine] = None) -> WorkflowResult:
        """Pause a currently running workflow."""
        state_machine = sm or WorkflowStateMachine(initial_state=plan.state)
        state_machine.transition_to(WorkflowState.PAUSED, reason="Workflow paused by user request.")
        plan.state = state_machine.current_state
        return self._build_result(
            plan, state_machine,
            [s.step_id for s in plan.steps if s.status == StepStatus.COMPLETED],
            {s.step_id: s.output for s in plan.steps if s.status == StepStatus.COMPLETED},
            datetime.now(timezone.utc).isoformat(),
            summary="Workflow paused."
        )

    def _build_result(
        self,
        plan: WorkflowPlan,
        state_machine: WorkflowStateMachine,
        executed_step_ids: List[str],
        step_outputs: Dict[str, Any],
        start_time: str,
        error: Optional[str] = None,
        summary: str = "",
    ) -> WorkflowResult:
        """Construct structured WorkflowResult with audit trail."""
        relevant_approvals = [
            req for req in self.approval_requests.values() if req.workflow_id == plan.workflow_id
        ]
        relevant_audits = [
            a for a in self.audit_events if a.get("workflow_id") == plan.workflow_id
        ]
        end_time = datetime.now(timezone.utc).isoformat()
        if not summary:
            summary = f"Workflow in state '{state_machine.current_state.value}'. Executed {len(executed_step_ids)}/{len(plan.steps)} steps."

        return WorkflowResult(
            workflow_id=plan.workflow_id,
            final_state=state_machine.current_state,
            executed_step_ids=executed_step_ids,
            step_outputs=step_outputs,
            approval_requests=relevant_approvals,
            audit_log=relevant_audits,
            error=error,
            start_time=start_time,
            end_time=end_time,
            summary=summary,
        )
