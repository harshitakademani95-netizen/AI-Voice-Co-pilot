"""
Reasoning Proposal & Approval Integration Service — Week 3 (Days 19–20).

Provides:
- Structured, validated, non-executing ReasoningProposal creation
- Persistent storage via ProposalStore
- Canonical ApprovalManager integration (PENDING, APPROVED, REJECTED, EXPIRED)
- Tamper detection via deterministic plan_hash verification
- Backend-enforced execution authorization via WorkflowExecutor
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from agentic_workflow.approval_policy import (
    ApprovalAlreadyResolvedError,
    ApprovalExpiredError,
    ApprovalManager,
    ApprovalNotFoundError,
    ExecutionBlockedError,
)
from agentic_workflow.executor import CancellationToken, WorkflowExecutor
from agentic_workflow.persistence import ProposalStore
from agentic_workflow.schemas import (
    ApprovalStatus,
    ProposalError,
    ProposalModificationError,
    ProposalStatus,
    ProposedStep,
    ReasoningProposal,
    RiskLevel,
    StepStatus,
    UnknownToolError,
    WorkflowPlan,
    WorkflowResult,
    WorkflowState,
    WorkflowStep,
)
from agentic_workflow.state_machine import WorkflowStateMachine
from agentic_workflow.tools import ToolRegistry
from agentic_workflow.validator import PlanValidator


class ProposalNotFoundError(ProposalError):
    """Raised when a requested proposal ID does not exist."""
    pass


class SessionOwnershipError(ProposalError):
    """Raised when a session attempts to access or act on a proposal owned by another session."""
    pass


class ProposalService:
    """Manages the full reasoning proposal lifecycle from creation to authorized execution."""

    def __init__(
        self,
        executor: Optional[WorkflowExecutor] = None,
        proposal_store: Optional[ProposalStore] = None,
        registry: Optional[ToolRegistry] = None,
        approval_manager: Optional[ApprovalManager] = None,
    ):
        self.executor = executor or WorkflowExecutor(
            tool_registry=registry,
            approval_manager=approval_manager,
        )
        self.registry = self.executor.tool_registry
        self.approval_manager = self.executor.approval_manager
        self.proposal_store = proposal_store or ProposalStore()
        self._validator = PlanValidator(registry=self.registry)
        self._restore_persisted_approvals()

    def _restore_persisted_approvals(self) -> None:
        """Rehydrate persisted proposal-bound approval requests into ApprovalManager."""
        for req in self.proposal_store.load_all_approvals():
            if self.approval_manager.get_request(req.approval_id) is None:
                self.approval_manager.restore_request(req)

    # ------------------------------------------------------------------
    # Day 19: Proposal Creation & Retrieval (Non-Executing)
    # ------------------------------------------------------------------

    def create_proposal(
        self,
        workflow_id: str,
        steps: List[Dict[str, Any] | ProposedStep],
        title: str = "",
        description: str = "",
        granted_scopes: Optional[List[str]] = None,
        ttl_seconds: Optional[int] = None,
        proposal_id: Optional[str] = None,
        reasoning_trace: Optional[Dict[str, Any]] = None,
        session_id: Optional[str] = None,
    ) -> ReasoningProposal:
        """
        Validate and persist a structured ReasoningProposal without executing any tools.
        """
        if not workflow_id or not workflow_id.strip():
            raise ProposalError("workflow_id must be a non-empty string.")
        if not steps:
            raise ProposalError("Proposal must contain at least one step.")

        proposed_steps: List[ProposedStep] = []
        wf_steps: List[WorkflowStep] = []
        dep_map: Dict[str, List[str]] = {}
        tools_seen: List[str] = []
        scopes_seen: List[str] = []
        expected_outputs: Dict[str, str] = {}
        highest_risk = RiskLevel.INFORMATIONAL
        risk_order = {
            RiskLevel.INFORMATIONAL: 0,
            RiskLevel.LOW: 1,
            RiskLevel.SENSITIVE: 2,
            RiskLevel.CRITICAL: 3,
        }

        for raw in steps:
            ps = raw if isinstance(raw, ProposedStep) else ProposedStep(**raw)
            spec = self.registry.get_spec(ps.tool_name)
            if spec is not None:
                ps.risk_level = spec.risk_level
                ps.is_consequential = ps.is_consequential or spec.is_consequential
                ps.required_scopes = list(spec.required_scopes)
                if risk_order[spec.risk_level] > risk_order[highest_risk]:
                    highest_risk = spec.risk_level
            if ps.tool_name not in tools_seen:
                tools_seen.append(ps.tool_name)
            for sc in ps.required_scopes:
                if sc not in scopes_seen:
                    scopes_seen.append(sc)
            dep_map[ps.step_id] = list(ps.dependencies)
            expected_outputs[ps.step_id] = ps.expected_output or f"Simulated output from {ps.tool_name}"

            proposed_steps.append(ps)
            wf_steps.append(
                WorkflowStep(
                    step_id=ps.step_id,
                    name=ps.name,
                    tool_name=ps.tool_name,
                    inputs=dict(ps.inputs),
                    is_consequential=ps.is_consequential,
                    dependencies=list(ps.dependencies),
                )
            )

        # Validate structure, cycles, dependencies, allow-listed tools, arguments, and scopes
        wf_plan = WorkflowPlan(
            workflow_id=workflow_id,
            description=description or title,
            steps=wf_steps,
        )
        self._validator.validate(wf_plan, granted_scopes=granted_scopes)

        kwargs: Dict[str, Any] = {
            "workflow_id": workflow_id,
            "title": title or description or f"Proposal for {workflow_id}",
            "description": description or title,
            "steps": proposed_steps,
            "dependencies": dep_map,
            "required_tools": tools_seen,
            "required_scopes": scopes_seen,
            "expected_outputs": expected_outputs,
            "risk_summary": {
                "highest_risk_level": highest_risk.value,
                "consequential_steps": [s.step_id for s in proposed_steps if s.is_consequential],
                "step_count": len(proposed_steps),
            },
            "validation_passed": True,
        }
        if proposal_id:
            kwargs["proposal_id"] = proposal_id
        if reasoning_trace is not None:
            kwargs["reasoning_trace"] = reasoning_trace
        if session_id is not None:
            kwargs["session_id"] = session_id

        proposal = ReasoningProposal(**kwargs)
        proposal.plan_hash = proposal.compute_plan_hash()

        # Bind proposal to canonical ApprovalManager (safe summary, no raw inputs)
        req = self.approval_manager.create_request(
            workflow_id=workflow_id,
            step_id=f"proposal:{proposal.proposal_id}",
            tool_name=",".join(tools_seen),
            inputs={"proposal_id": proposal.proposal_id, "step_count": len(proposed_steps)},
            reason=f"Approval required before executing proposal '{proposal.proposal_id}'.",
            risk_level=highest_risk,
            ttl_seconds=ttl_seconds,
        )
        proposal.approval_id = req.approval_id
        proposal.approval_status = req.status
        proposal.status = ProposalStatus.PENDING

        self.proposal_store.save(proposal)
        self.proposal_store.save_approval(req)
        self.executor._record_audit_event(
            event_type="proposal_created",
            workflow_id=workflow_id,
            approval_id=req.approval_id,
            status=proposal.status.value,
            correlation_id=proposal.proposal_id,
            outcome=f"Proposal '{proposal.proposal_id}' created with {len(proposed_steps)} step(s)",
        )
        return proposal

    def verify_session_ownership(self, proposal_id: str, session_id: str) -> ReasoningProposal:
        """
        Verify that the persisted proposal is owned by `session_id`.
        Raises ProposalNotFoundError if missing, or SessionOwnershipError on mismatch.
        """
        proposal = self.get_proposal(proposal_id)
        if not proposal.session_id or proposal.session_id != session_id:
            raise SessionOwnershipError(
                f"Proposal '{proposal_id}' does not belong to session '{session_id}'."
            )
        return proposal

    def _persist_terminal_state(
        self,
        proposal: ReasoningProposal,
        progress_event_type: str,
        reason: str,
    ) -> None:
        """
        Keep checkpoint, proposal, and progress events consistent on rejection or expiry
        without emitting duplicate terminal progress events.
        """
        plan = proposal.to_workflow_plan()
        existing_ckpt = self.executor.get_checkpoint(proposal.workflow_id)
        if existing_ckpt is not None:
            completed_set = set(existing_ckpt.completed_step_ids)
            for st in plan.steps:
                if st.step_id in completed_set:
                    st.status = StepStatus.COMPLETED
                    st.output = existing_ckpt.step_outputs.get(st.step_id)
                else:
                    st.status = StepStatus.CANCELLED
        else:
            for st in plan.steps:
                st.status = StepStatus.CANCELLED

        sm = WorkflowStateMachine(initial_state=WorkflowState.CANCELLED)
        plan.state = WorkflowState.CANCELLED

        already_emitted = any(
            e.workflow_id == proposal.workflow_id and e.event_type == progress_event_type
            for e in self.executor.progress_emitter.get_events(proposal.workflow_id)
        )
        if not already_emitted:
            self.executor._emit_progress(
                plan,
                event_type=progress_event_type,
                status=WorkflowState.CANCELLED.value,
                message=reason,
            )
        self.executor._save_checkpoint(plan, sm)

    def _sync_approval_state(self, proposal: ReasoningProposal) -> ReasoningProposal:
        """Synchronize proposal status with canonical ApprovalManager (including expiry)."""
        if not proposal.approval_id:
            return proposal
        req = self.approval_manager.get_request(proposal.approval_id)
        if req is None:
            return proposal

        newly_expired = False
        if req.status == ApprovalStatus.PENDING and self.approval_manager.is_expired(req.approval_id):
            req.expire()
            newly_expired = True
            self.proposal_store.save_approval(req)
            self.executor._record_audit_event(
                event_type="expired",
                workflow_id=proposal.workflow_id,
                approval_id=req.approval_id,
                status="expired",
                correlation_id=proposal.proposal_id,
                outcome=f"Proposal '{proposal.proposal_id}' approval expired",
            )

        if proposal.status != ProposalStatus.EXECUTED:
            prev_status = proposal.status
            proposal.approval_status = req.status
            if req.status == ApprovalStatus.EXPIRED:
                proposal.status = ProposalStatus.EXPIRED
            elif req.status == ApprovalStatus.REJECTED:
                proposal.status = ProposalStatus.REJECTED
            elif req.status == ApprovalStatus.APPROVED:
                proposal.status = ProposalStatus.APPROVED
            else:
                proposal.status = ProposalStatus.PENDING
            proposal.updated_at = datetime.now(timezone.utc).isoformat()
            self.proposal_store.save(proposal)
            if newly_expired or (req.status == ApprovalStatus.EXPIRED and prev_status != ProposalStatus.EXPIRED):
                self._persist_terminal_state(
                    proposal,
                    progress_event_type="approval_expired",
                    reason=f"Proposal '{proposal.proposal_id}' approval expired.",
                )
        return proposal

    def get_proposal(self, proposal_id: str) -> ReasoningProposal:
        proposal = self.proposal_store.load(proposal_id)
        if proposal is None:
            raise ProposalNotFoundError(f"Proposal '{proposal_id}' not found.")
        return self._sync_approval_state(proposal)

    def list_proposals(self) -> List[ReasoningProposal]:
        return [self._sync_approval_state(p) for p in self.proposal_store.list_all()]

    # ------------------------------------------------------------------
    # Day 20: Approval, Rejection, Status & Authorized Execution
    # ------------------------------------------------------------------

    def approve_proposal(
        self,
        proposal_id: str,
        by: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> ReasoningProposal:
        proposal = self.get_proposal(proposal_id)
        if not proposal.approval_id:
            raise ProposalError(f"Proposal '{proposal_id}' has no associated approval request.")

        req = self.approval_manager.approve(proposal.approval_id, by=by, comment=comment)
        proposal.approval_status = req.status
        proposal.status = ProposalStatus.APPROVED
        proposal.updated_at = datetime.now(timezone.utc).isoformat()
        self.proposal_store.save(proposal)
        self.proposal_store.save_approval(req)

        self.executor._record_audit_event(
            event_type="proposal_approved",
            workflow_id=proposal.workflow_id,
            approval_id=req.approval_id,
            actor=by,
            status=proposal.status.value,
            correlation_id=proposal.proposal_id,
            outcome=f"Proposal '{proposal_id}' approved by {by or 'unknown'}",
        )
        return proposal

    def reject_proposal(
        self,
        proposal_id: str,
        by: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> ReasoningProposal:
        proposal = self.get_proposal(proposal_id)
        if not proposal.approval_id:
            raise ProposalError(f"Proposal '{proposal_id}' has no associated approval request.")

        req = self.approval_manager.reject(proposal.approval_id, by=by, comment=comment)
        proposal.approval_status = req.status
        proposal.status = ProposalStatus.REJECTED
        proposal.updated_at = datetime.now(timezone.utc).isoformat()
        self.proposal_store.save(proposal)
        self.proposal_store.save_approval(req)

        self.executor._record_audit_event(
            event_type="proposal_rejected",
            workflow_id=proposal.workflow_id,
            approval_id=req.approval_id,
            actor=by,
            status=proposal.status.value,
            correlation_id=proposal.proposal_id,
            outcome=f"Proposal '{proposal_id}' rejected by {by or 'unknown'}",
        )
        self._persist_terminal_state(
            proposal,
            progress_event_type="workflow_cancelled",
            reason=f"Proposal '{proposal_id}' rejected by {by or 'unknown'}.",
        )
        return proposal

    def get_approval_status(self, proposal_id: str) -> Dict[str, Any]:
        proposal = self.get_proposal(proposal_id)
        req = self.approval_manager.get_request(proposal.approval_id) if proposal.approval_id else None
        return {
            "proposal_id": proposal.proposal_id,
            "workflow_id": proposal.workflow_id,
            "approval_id": proposal.approval_id,
            "approval_status": proposal.approval_status.value,
            "proposal_status": proposal.status.value,
            "decided_by": req.decided_by if req else None,
            "resolved_at": req.resolved_at if req else None,
            "expires_at": req.expires_at if req else None,
            "is_consumed": req.is_consumed if req else False,
            "is_expired": (
                self.approval_manager.is_expired(req.approval_id)
                if req is not None
                else proposal.approval_status == ApprovalStatus.EXPIRED
            ),
        }

    def execute_proposal(
        self,
        proposal_id: str,
        granted_scopes: Optional[List[str]] = None,
        cancellation_token: Optional[CancellationToken] = None,
    ) -> WorkflowResult:
        """
        Execute a proposal ONLY if:
        1. It has not been modified after creation/approval (plan_hash matches).
        2. Its bound approval is APPROVED, unexpired, and unconsumed.
        3. The approval belongs to this proposal's workflow_id.
        4. Plan validation and permission scopes pass.
        """
        proposal = self.get_proposal(proposal_id)

        # 1. Tamper detection
        if proposal.compute_plan_hash() != proposal.plan_hash:
            self.executor._record_audit_event(
                event_type="execution_blocked",
                workflow_id=proposal.workflow_id,
                approval_id=proposal.approval_id,
                status="blocked",
                correlation_id=proposal.proposal_id,
                outcome=f"Execution blocked: proposal '{proposal_id}' modified after approval",
            )
            raise ProposalModificationError(
                f"Proposal '{proposal_id}' was modified after approval and cannot execute."
            )

        if not proposal.approval_id:
            raise ExecutionBlockedError(f"Proposal '{proposal_id}' has no approval record.")

        # 2 & 3. Atomically validate, verify binding, and consume approval BEFORE execution
        try:
            req = self.approval_manager.acquire_for_execution(
                proposal.approval_id,
                expected_workflow_id=proposal.workflow_id,
                expected_step_id=f"proposal:{proposal.proposal_id}",
            )
            self.proposal_store.save_approval(req)
        except (ApprovalExpiredError, ExecutionBlockedError, ApprovalNotFoundError) as exc:
            self.executor._record_audit_event(
                event_type="execution_blocked",
                workflow_id=proposal.workflow_id,
                approval_id=proposal.approval_id,
                status="blocked",
                correlation_id=proposal.proposal_id,
                outcome=f"Proposal '{proposal_id}' execution blocked: {exc}",
            )
            self._sync_approval_state(proposal)
            raise

        # 4. Revalidate plan & scopes before execution
        plan = proposal.to_workflow_plan()
        self._validator.validate(plan, granted_scopes=granted_scopes)

        # Pre-authorize any consequential steps for this approved proposal run
        for step in plan.steps:
            if self.executor.is_step_consequential(step):
                step_req = self.approval_manager.create_request(
                    workflow_id=plan.workflow_id,
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    inputs=step.inputs,
                    reason=f"Authorized via approved proposal '{proposal.proposal_id}'.",
                    risk_level=self.executor.get_step_risk_level(step),
                    run_id=plan.run_id,
                )
                self.approval_manager.approve(
                    step_req.approval_id,
                    by=req.decided_by or "proposal-approver",
                    comment=f"Authorized by proposal '{proposal.proposal_id}'",
                )

        self.executor._record_audit_event(
            event_type="execution_authorized",
            workflow_id=proposal.workflow_id,
            run_id=plan.run_id,
            approval_id=req.approval_id,
            actor=req.decided_by,
            status="authorized",
            correlation_id=proposal.proposal_id,
            outcome=f"Proposal '{proposal_id}' authorized for execution",
        )

        result = self.executor.execute(
            plan,
            granted_scopes=granted_scopes,
            cancellation_token=cancellation_token,
        )

        proposal.status = ProposalStatus.EXECUTED
        proposal.execution_result = result.to_dict()
        proposal.updated_at = datetime.now(timezone.utc).isoformat()
        self.proposal_store.save(proposal)
        return result


# ---------------------------------------------------------------------------
# Phase 2: ReasoningResult -> ReasoningProposal Adapter
# ---------------------------------------------------------------------------

# Explicit allow-listed mapping from ReasoningResult.action_type to harmless mock tools.
# Any action_type outside this mapping (including destructive actions like 'delete_files')
# is rejected safely.
SUPPORTED_REASONING_ACTIONS: Dict[str, Dict[str, Any]] = {
    "mock_task_checker": {
        "tool_name": "mock_task_checker",
        "step_name": "Inspect Mock Task",
        "is_consequential": False,
        "expected_output": "Simulated task status",
    },
    "search_workspace": {
        "tool_name": "mock_task_checker",
        "step_name": "Inspect Workspace Task",
        "is_consequential": False,
        "expected_output": "Simulated workspace inspection result",
    },
    "mock_report_generator": {
        "tool_name": "mock_report_generator",
        "step_name": "Generate Mock Report",
        "is_consequential": True,
        "expected_output": "Simulated report ID",
    },
    "move_files": {
        "tool_name": "mock_report_generator",
        "step_name": "Generate File Action Audit Report",
        "is_consequential": True,
        "expected_output": "Simulated file-action summary report (mock mode)",
    },
}


class ReasoningProposalAdapter:
    """
    Converts a canonical ReasoningResult into a validated, non-executing
    ReasoningProposal via ProposalService.create_proposal.
    """

    def __init__(self, proposal_service: ProposalService):
        self.proposal_service = proposal_service

    def from_reasoning_result(
        self,
        reasoning_result: Any,
        workflow_id: str,
        granted_scopes: Optional[List[str]] = None,
        task_id: str = "task-audit-101",
        report_title: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> ReasoningProposal:
        """
        Interpret ReasoningResult fields and build a validated ReasoningProposal
        without executing any tools.
        """
        status = getattr(reasoning_result, "status", None)
        if status != "success":
            raise ProposalError(
                f"Cannot create proposal from reasoning result with status '{status}'."
            )

        action_required = bool(getattr(reasoning_result, "action_required", False))
        action_type = getattr(reasoning_result, "action_type", None)
        requires_approval = bool(getattr(reasoning_result, "requires_approval", False))
        risk_val = getattr(reasoning_result, "risk_level", None)
        risk_str = risk_val.value if hasattr(risk_val, "value") else str(risk_val or "A")

        if not action_required or not action_type:
            raise ProposalError(
                "ReasoningResult does not propose an executable action (action_required=False)."
            )

        if action_type not in SUPPORTED_REASONING_ACTIONS:
            raise UnknownToolError(
                f"Unsupported or disallowed reasoning action_type '{action_type}'. "
                f"Supported actions: {sorted(SUPPORTED_REASONING_ACTIONS.keys())}."
            )

        mapping = SUPPORTED_REASONING_ACTIONS[action_type]
        tool_name = mapping["tool_name"]
        is_consequential = bool(mapping["is_consequential"] or requires_approval or risk_str in ("C", "D"))

        if tool_name == "mock_task_checker":
            inputs = {"task_id": task_id}
        else:
            inputs = {"title": report_title or f"Action Report ({action_type})"}

        steps = [
            {
                "step_id": "step-1",
                "name": mapping["step_name"],
                "description": f"Derived from reasoning action '{action_type}' (risk={risk_str}).",
                "tool_name": tool_name,
                "inputs": inputs,
                "is_consequential": is_consequential,
                "expected_output": mapping["expected_output"],
            }
        ]

        safe_trace = {
            "request_id": getattr(reasoning_result, "request_id", None),
            "status": status,
            "action_type": action_type,
            "risk_level": risk_str,
            "requires_approval": is_consequential,
            "confidence": getattr(reasoning_result, "confidence", None),
            "prompt_version": getattr(reasoning_result, "prompt_version", None),
        }

        return self.proposal_service.create_proposal(
            workflow_id=workflow_id,
            steps=steps,
            title=f"Proposal for {action_type}",
            description=f"Generated from ReasoningResult {safe_trace['request_id']}",
            granted_scopes=granted_scopes,
            ttl_seconds=ttl_seconds,
            reasoning_trace=safe_trace,
            session_id=session_id,
        )
