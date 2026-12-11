"""
Safe Executor — Week 2 Compatibility Adapter (Days 12–13)

Delegates execution, approval gating, per-tool timeouts, bounded retries,
and cancellation to the canonical WorkflowExecutor in executor.py while
preserving the SafeExecutor constructor signature and InvalidPlanError -> FAILED
WorkflowResult behavior expected by Week 2 callers.

No external actions. Mock mode only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from agentic_workflow.approval_policy import ApprovalManager
from agentic_workflow.executor import (
    CancellationToken,
    StepExecutionRecord,
    WorkflowExecutor,
)
from agentic_workflow.schemas import (
    InvalidPlanError,
    WorkflowPlan,
    WorkflowResult,
    WorkflowState,
)
from agentic_workflow.state_machine import WorkflowStateMachine
from agentic_workflow.tools import ToolRegistry

DEFAULT_STEP_TIMEOUT_SECONDS: Optional[float] = None
DEFAULT_MAX_RETRIES: Optional[int] = None
DEFAULT_RETRY_DELAY_SECONDS: float = 0.0


class SafeExecutor(WorkflowExecutor):
    """
    Backward-compatible Week 2 adapter over the canonical WorkflowExecutor.

    All execution, approval gating, per-tool timeouts, bounded retries,
    cancellation, and audit logging run through WorkflowExecutor.
    """

    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        approval_manager: Optional[ApprovalManager] = None,
        step_timeout_seconds: Optional[float] = DEFAULT_STEP_TIMEOUT_SECONDS,
        max_retries: Optional[int] = DEFAULT_MAX_RETRIES,
        retry_delay_seconds: float = DEFAULT_RETRY_DELAY_SECONDS,
    ):
        super().__init__(
            tool_registry=registry,
            step_timeout_seconds=step_timeout_seconds,
            max_retries=max_retries,
            retry_delay_seconds=retry_delay_seconds,
            approval_manager=approval_manager,
        )

    @property
    def registry(self) -> ToolRegistry:
        return self.tool_registry

    @registry.setter
    def registry(self, value: ToolRegistry) -> None:
        self.tool_registry = value

    def execute(
        self,
        plan: WorkflowPlan,
        sm: Optional[WorkflowStateMachine] = None,
        cancellation_token: Optional[CancellationToken] = None,
        granted_scopes: Optional[List[str]] = None,
        step_timeout_seconds: Optional[float] = None,
    ) -> WorkflowResult:
        """
        Validate with PlanValidator (returning a FAILED WorkflowResult on
        InvalidPlanError) and delegate execution to WorkflowExecutor.execute().
        """
        try:
            self._validator.validate(plan, granted_scopes=granted_scopes)
        except InvalidPlanError as exc:
            sm_local = sm or WorkflowStateMachine(initial_state=plan.state)
            if not sm_local.is_terminal():
                sm_local.transition_to(WorkflowState.FAILED, reason=str(exc))
            plan.state = sm_local.current_state
            return self._build_result(
                plan,
                sm_local,
                [],
                {},
                datetime.now(timezone.utc).isoformat(),
                error=str(exc),
                summary=f"Plan validation failed: {exc}",
            )

        return super().execute(
            plan=plan,
            sm=sm,
            granted_scopes=granted_scopes,
            cancellation_token=cancellation_token,
            step_timeout_seconds=step_timeout_seconds,
        )
