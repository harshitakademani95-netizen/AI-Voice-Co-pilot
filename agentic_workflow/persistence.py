"""
Atomic JSON Persistence Store for Workflow and Approval State (W4).

Ensures that workflow plans, state machine state, approval requests (including
single-use `is_consumed`, `rejected`, and `expired` records), and audit events
survive server restarts, and that a restart never allows an approval to be reused.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Set

from agentic_workflow.schemas import ApprovalRequest, WorkflowPlan, WorkflowState


DEFAULT_STATE_FILE = Path(__file__).resolve().parent.parent / "data" / "workflow_state.json"


class WorkflowStateStore:
    """Thread-safe, atomic JSON file store for workflow and approval state."""

    def __init__(self, state_file: Optional[Path | str] = None):
        self.state_file = Path(state_file) if state_file else DEFAULT_STATE_FILE
        self._lock = threading.RLock()

    def save(
        self,
        plan: Optional[WorkflowPlan],
        state: WorkflowState,
        approval_requests: Dict[str, ApprovalRequest],
        audit_events: List[Dict[str, Any]],
        logs: List[str],
        session_id: str,
        consumed_approval_ids: Optional[Set[str]] = None,
    ) -> None:
        """Atomically persist workflow and approval state to disk."""
        with self._lock:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "session_id": session_id,
                "state": state.value,
                "plan": plan.model_dump() if plan is not None else None,
                "approval_requests": {
                    aid: req.model_dump() for aid, req in approval_requests.items()
                },
                "consumed_approval_ids": sorted(
                    (consumed_approval_ids or set())
                    | {aid for aid, req in approval_requests.items() if req.is_consumed}
                ),
                "audit_events": list(audit_events),
                "logs": list(logs),
            }
            tmp_path = self.state_file.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.state_file)

    def load(self) -> Optional[Dict[str, Any]]:
        """Load persisted workflow and approval state from disk, or None if absent."""
        with self._lock:
            if not self.state_file.exists():
                return None
            with open(self.state_file, "r", encoding="utf-8") as f:
                raw = json.load(f)

            plan = WorkflowPlan(**raw["plan"]) if raw.get("plan") else None
            state = WorkflowState(raw["state"]) if raw.get("state") else WorkflowState.DRAFT
            approvals: Dict[str, ApprovalRequest] = {
                aid: ApprovalRequest(**req_data)
                for aid, req_data in raw.get("approval_requests", {}).items()
            }
            consumed_ids: Set[str] = set(raw.get("consumed_approval_ids", []))
            for aid, req in approvals.items():
                if aid in consumed_ids:
                    req.is_consumed = True

            return {
                "session_id": raw.get("session_id", "session-001"),
                "state": state,
                "plan": plan,
                "approval_requests": approvals,
                "consumed_approval_ids": consumed_ids,
                "audit_events": list(raw.get("audit_events", [])),
                "logs": list(raw.get("logs", [])),
            }

    def clear(self) -> None:
        """Remove persisted state file (intended for test isolation)."""
        with self._lock:
            if self.state_file.exists():
                self.state_file.unlink()
