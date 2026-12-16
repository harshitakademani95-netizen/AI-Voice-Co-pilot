"""
Approval and Rejection Logic with Expiry — Week 2 (Days 10–11)

Implements:
- Approval functionality
- Rejection functionality
- Approval expiry (time-to-live in seconds)
- Expired approval detection
- Prevention of execution after rejection
- Prevention of execution after expiry
- Safe audit events for approval, rejection, and expiry

Invariants:
- A rejected approval GUARANTEES no tool is executed.
- An expired approval GUARANTEES no tool is executed.
- An unconsumed, valid APPROVED approval is the ONLY ticket to execution.
- All decisions are recorded in audit log with timestamps.

No external actions. Mock mode only.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
from typing import Any, Dict, List, Optional
import uuid

from agentic_workflow.schemas import (
    ApprovalExpiredError,
    ApprovalRequest,
    ApprovalStatus,
    AuditEvent,
    RiskLevel,
)


# ---------------------------------------------------------------------------
# Approval Errors
# ---------------------------------------------------------------------------

class ApprovalError(Exception):
    """Base class for approval policy violations."""
    pass


class ApprovalAlreadyResolvedError(ApprovalError):
    """Raised when an already-resolved approval is acted on again."""
    pass


class ApprovalNotFoundError(ApprovalError):
    """Raised when an approval ID cannot be located."""
    pass


class ExecutionBlockedError(ApprovalError):
    """Raised when execution is attempted without a valid, unconsumed approval."""
    pass


# Audit Event: Reuses canonical AuditEvent from agentic_workflow.schemas


# ---------------------------------------------------------------------------
# ApprovalManager
# ---------------------------------------------------------------------------

DEFAULT_TTL_SECONDS = 300  # 5 minutes default expiry


class ApprovalManager:
    """
    Manages the full approval lifecycle:
    - Creating approval requests with optional TTL
    - Approving / rejecting pending requests
    - Detecting and marking expired approvals
    - Blocking execution on rejected or expired approvals
    - Maintaining an immutable audit log
    """

    def __init__(self, default_ttl_seconds: int = DEFAULT_TTL_SECONDS):
        self.default_ttl_seconds = default_ttl_seconds
        self._lock = threading.RLock()
        self._per_approval_locks: Dict[str, threading.Lock] = {}
        self._requests: Dict[str, ApprovalRequest] = {}
        self._ttl_map: Dict[str, int] = {}          # approval_id -> TTL seconds
        self._created_at_map: Dict[str, datetime] = {}  # approval_id -> creation datetime
        self._consumed_ids: set[str] = set()
        self._audit_log: List[AuditEvent] = []

    def _get_approval_lock(self, approval_id: str) -> threading.Lock:
        with self._lock:
            if approval_id not in self._per_approval_locks:
                self._per_approval_locks[approval_id] = threading.Lock()
            return self._per_approval_locks[approval_id]

    def acquire_for_execution(
        self,
        approval_id: str,
        expected_workflow_id: Optional[str] = None,
        expected_step_id: Optional[str] = None,
    ) -> ApprovalRequest:
        """
        Atomically validate and consume an approval BEFORE protected execution begins.
        Uses a per-approval lock so concurrent requests on different approvals do not
        block each other, while two threads racing on the same approval cannot both pass.
        """
        lock = self._get_approval_lock(approval_id)
        with lock:
            req = self._get_or_raise(approval_id)
            self._raise_if_expired(req)

            if expected_workflow_id is not None and req.workflow_id != expected_workflow_id:
                raise ExecutionBlockedError(
                    f"Approval '{approval_id}' is bound to workflow '{req.workflow_id}', not '{expected_workflow_id}'."
                )
            if expected_step_id is not None and req.step_id != expected_step_id:
                raise ExecutionBlockedError(
                    f"Approval '{approval_id}' is not bound to '{expected_step_id}'."
                )

            if req.status == ApprovalStatus.REJECTED:
                self._audit(
                    event_type="execution_blocked",
                    approval_id=approval_id,
                    workflow_id=req.workflow_id,
                    step_id=req.step_id,
                    actor=req.decided_by,
                    comment="Execution blocked: approval rejected.",
                    run_id=req.run_id,
                    tool_name=req.tool_name,
                )
                raise ExecutionBlockedError(
                    f"Approval '{approval_id}' was explicitly rejected by '{req.decided_by}'. "
                    f"Execution is permanently blocked for step '{req.step_id}'."
                )
            if req.status == ApprovalStatus.PENDING:
                raise ExecutionBlockedError(
                    f"Approval '{approval_id}' is still pending. "
                    f"Execution is blocked for step '{req.step_id}' until approval is granted."
                )
            if req.is_consumed or approval_id in self._consumed_ids:
                req.is_consumed = True
                self._audit(
                    event_type="execution_blocked",
                    approval_id=approval_id,
                    workflow_id=req.workflow_id,
                    step_id=req.step_id,
                    actor=None,
                    comment="Execution blocked: approval already consumed.",
                    run_id=req.run_id,
                    tool_name=req.tool_name,
                )
                raise ExecutionBlockedError(
                    f"Approval '{approval_id}' has already been consumed. "
                    f"A fresh approval is required for step '{req.step_id}'."
                )

            # Atomically consume BEFORE returning so no concurrent thread can also authorize
            req.consume()
            self._consumed_ids.add(approval_id)
            self._audit(
                event_type="consumed",
                approval_id=approval_id,
                workflow_id=req.workflow_id,
                step_id=req.step_id,
                actor=req.decided_by,
                comment="Approval atomically reserved and consumed prior to execution.",
                run_id=req.run_id,
                tool_name=req.tool_name,
            )
            return req

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create_request(
        self,
        workflow_id: str,
        step_id: str,
        tool_name: str,
        inputs: Dict[str, Any],
        reason: str,
        risk_level: RiskLevel = RiskLevel.SENSITIVE,
        run_id: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
    ) -> ApprovalRequest:
        """
        Create and register a new approval request.

        Args:
            workflow_id: The parent workflow's ID.
            step_id: The step awaiting approval.
            tool_name: The tool to be authorized.
            inputs: The tool arguments to be authorized.
            reason: Human-readable justification.
            risk_level: Safety risk rating.
            run_id: Optional per-run instance ID.
            ttl_seconds: Seconds until this request expires. Uses default if None.

        Returns:
            The created ApprovalRequest.
        """
        approval_id = f"appr-{uuid.uuid4().hex[:8]}"
        now = datetime.now(timezone.utc)
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds
        expires_at = (now + timedelta(seconds=ttl)).isoformat()

        request = ApprovalRequest(
            approval_id=approval_id,
            workflow_id=workflow_id,
            run_id=run_id,
            step_id=step_id,
            tool_name=tool_name,
            inputs=inputs,
            reason=reason,
            risk_level=risk_level,
            status=ApprovalStatus.PENDING,
            expires_at=expires_at,
        )
        self._requests[approval_id] = request
        self._ttl_map[approval_id] = ttl
        self._created_at_map[approval_id] = now

        self._audit(
            event_type="created",
            approval_id=approval_id,
            workflow_id=workflow_id,
            step_id=step_id,
            actor=None,
            comment="Approval request created.",
            run_id=run_id,
            tool_name=tool_name,
        )
        return request

    def approve(
        self,
        approval_id: str,
        by: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> ApprovalRequest:
        """
        Approve a pending request.

        Raises:
            ApprovalNotFoundError: ID not found.
            ApprovalExpiredError: Request has expired.
            ApprovalAlreadyResolvedError: Already approved/rejected.
        """
        req = self._get_or_raise(approval_id)
        self._raise_if_expired(req)
        self._raise_if_resolved(req)

        req.approve(by=by, comment=comment)
        self._audit(
            event_type="approved",
            approval_id=approval_id,
            workflow_id=req.workflow_id,
            step_id=req.step_id,
            actor=by,
            comment=comment,
        )
        return req

    def reject(
        self,
        approval_id: str,
        by: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> ApprovalRequest:
        """
        Reject a pending request.

        Raises:
            ApprovalNotFoundError: ID not found.
            ApprovalExpiredError: Request has expired.
            ApprovalAlreadyResolvedError: Already approved/rejected.
        """
        req = self._get_or_raise(approval_id)
        self._raise_if_expired(req)
        self._raise_if_resolved(req)

        req.reject(by=by, comment=comment)
        self._audit(
            event_type="rejected",
            approval_id=approval_id,
            workflow_id=req.workflow_id,
            step_id=req.step_id,
            actor=by,
            comment=comment,
        )
        return req

    def assert_executable(self, approval_id: str) -> ApprovalRequest:
        """
        Assert that this approval authorizes execution RIGHT NOW.

        Checks:
        1. Exists
        2. Not expired
        3. Status == APPROVED
        4. Not already consumed

        Raises:
            ApprovalNotFoundError, ApprovalExpiredError, ExecutionBlockedError
        """
        req = self._get_or_raise(approval_id)
        self._raise_if_expired(req)

        if req.status == ApprovalStatus.REJECTED:
            self._audit(
                event_type="execution_blocked",
                approval_id=approval_id,
                workflow_id=req.workflow_id,
                step_id=req.step_id,
                actor=req.decided_by,
                comment="Execution blocked: approval rejected.",
                run_id=req.run_id,
                tool_name=req.tool_name,
            )
            raise ExecutionBlockedError(
                f"Approval '{approval_id}' was explicitly rejected by '{req.decided_by}'. "
                f"Execution is permanently blocked for step '{req.step_id}'."
            )
        if req.status == ApprovalStatus.PENDING:
            raise ExecutionBlockedError(
                f"Approval '{approval_id}' is still pending. "
                f"Execution is blocked for step '{req.step_id}' until approval is granted."
            )
        if req.is_consumed or approval_id in self._consumed_ids:
            req.is_consumed = True
            self._audit(
                event_type="execution_blocked",
                approval_id=approval_id,
                workflow_id=req.workflow_id,
                step_id=req.step_id,
                actor=None,
                comment="Execution blocked: approval already consumed.",
                run_id=req.run_id,
                tool_name=req.tool_name,
            )
            raise ExecutionBlockedError(
                f"Approval '{approval_id}' has already been consumed. "
                f"A fresh approval is required for step '{req.step_id}'."
            )
        return req

    def consume(self, approval_id: str) -> None:
        """Mark an approval as consumed after successful execution."""
        req = self._get_or_raise(approval_id)
        req.consume()
        self._consumed_ids.add(approval_id)
        self._audit(
            event_type="consumed",
            approval_id=approval_id,
            workflow_id=req.workflow_id,
            step_id=req.step_id,
            actor=None,
            comment="Approval consumed after successful tool execution.",
            run_id=req.run_id,
            tool_name=req.tool_name,
        )

    def is_expired(self, approval_id: str) -> bool:
        """Check if an approval has passed its TTL."""
        if approval_id not in self._requests:
            return False
        return self._check_expired(approval_id)

    def get_request(self, approval_id: str) -> Optional[ApprovalRequest]:
        """Return request or None."""
        return self._requests.get(approval_id)

    def get_all_requests(self) -> Dict[str, ApprovalRequest]:
        """Return all tracked requests."""
        return dict(self._requests)

    def get_audit_log(self) -> List[AuditEvent]:
        """Return a copy of the full audit log."""
        return list(self._audit_log)

    def clear(self, preserve_consumed: bool = False) -> None:
        """Reset all state (for test isolation)."""
        self._requests.clear()
        self._ttl_map.clear()
        self._created_at_map.clear()
        if not preserve_consumed:
            self._consumed_ids.clear()
        self._audit_log.clear()

    def restore_request(self, req: ApprovalRequest) -> None:
        """Restore a persisted ApprovalRequest into memory without altering its state."""
        self._requests[req.approval_id] = req
        if req.is_consumed:
            self._consumed_ids.add(req.approval_id)
        try:
            created = datetime.fromisoformat(req.created_at)
            self._created_at_map[req.approval_id] = created
            if req.expires_at:
                exp = datetime.fromisoformat(req.expires_at)
                self._ttl_map[req.approval_id] = max(0, int((exp - created).total_seconds()))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_or_raise(self, approval_id: str) -> ApprovalRequest:
        req = self._requests.get(approval_id)
        if req is None:
            raise ApprovalNotFoundError(
                f"Approval request '{approval_id}' not found."
            )
        return req

    def _check_expired(self, approval_id: str) -> bool:
        """Return True if approval has exceeded its TTL or is marked expired."""
        req = self._requests.get(approval_id)
        if req is not None and req.is_expired():
            return True
        created = self._created_at_map.get(approval_id)
        ttl = self._ttl_map.get(approval_id)
        if created is None or ttl is None:
            return False
        now = datetime.now(timezone.utc)
        return (now - created) > timedelta(seconds=ttl)

    def _raise_if_expired(self, req: ApprovalRequest) -> None:
        if self._check_expired(req.approval_id):
            if req.status != ApprovalStatus.EXPIRED:
                req.expire()
            # Emit audit event once
            already_logged = any(
                e.event_type == "expired" and e.approval_id == req.approval_id
                for e in self._audit_log
            )
            if not already_logged:
                self._audit(
                    event_type="expired",
                    approval_id=req.approval_id,
                    workflow_id=req.workflow_id,
                    step_id=req.step_id,
                    actor=None,
                    comment=f"TTL of {self._ttl_map.get(req.approval_id)}s exceeded.",
                    run_id=req.run_id,
                    tool_name=req.tool_name,
                )
            raise ApprovalExpiredError(
                f"Approval '{req.approval_id}' for step '{req.step_id}' has expired. "
                f"A new approval request must be created."
            )

    def _raise_if_resolved(self, req: ApprovalRequest) -> None:
        if req.status != ApprovalStatus.PENDING:
            raise ApprovalAlreadyResolvedError(
                f"Approval '{req.approval_id}' has already been resolved "
                f"with status '{req.status.value}'. Cannot modify a resolved approval."
            )

    def _audit(
        self,
        event_type: str,
        approval_id: str,
        workflow_id: str,
        step_id: str,
        actor: Optional[str],
        comment: Optional[str],
        run_id: Optional[str] = None,
        tool_name: Optional[str] = None,
    ) -> None:
        event = AuditEvent(
            event_type=event_type,
            approval_id=approval_id,
            workflow_id=workflow_id,
            run_id=run_id,
            step_id=step_id,
            tool_name=tool_name,
            actor=actor,
            outcome=comment,
        )
        self._audit_log.append(event)
