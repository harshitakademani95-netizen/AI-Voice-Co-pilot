"""
Atomic JSON Persistence Store for Workflow and Approval State (W4).

Ensures that workflow plans, state machine state, approval requests (including
single-use `is_consumed`, `rejected`, and `expired` records), and audit events
survive server restarts, and that a restart never allows an approval to be reused.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional, Set

from agentic_workflow.schemas import (
    ApprovalRequest,
    CheckpointError,
    IdempotencyRecord,
    IdempotencyStatus,
    ProposalError,
    ReasoningProposal,
    WorkflowCheckpoint,
    WorkflowPlan,
    WorkflowState,
)


DEFAULT_STATE_FILE = Path(__file__).resolve().parent.parent / "data" / "workflow_state.json"
DEFAULT_CHECKPOINT_DIR = Path(__file__).resolve().parent.parent / "data" / "checkpoints"
DEFAULT_PROPOSAL_DIR = Path(__file__).resolve().parent.parent / "data" / "proposals"
SUPPORTED_CHECKPOINT_VERSION = 1


def _atomic_replace(tmp_path: Path, target: Path) -> None:
    """Atomically replace target with tmp_path, tolerating transient Windows locks."""
    for attempt in range(8):
        try:
            os.replace(tmp_path, target)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.01)


def derive_idempotency_key(workflow_id: str, step_id: str) -> str:
    """Derive a deterministic idempotency key from workflow identity and step identity."""
    raw = f"{workflow_id}:{step_id}".encode("utf-8")
    return f"idem-{hashlib.sha256(raw).hexdigest()[:16]}"


class IdempotencyStore:
    """Thread-safe store tracking step execution state per deterministic idempotency key."""

    def __init__(self, default_lease_seconds: float = 300.0) -> None:
        self._lock = threading.RLock()
        self._records: Dict[str, IdempotencyRecord] = {}
        self.default_lease_seconds = default_lease_seconds

    def get(self, key: str) -> Optional[IdempotencyRecord]:
        with self._lock:
            return self._records.get(key)

    @staticmethod
    def is_lease_expired(rec: IdempotencyRecord, current_time: Optional[datetime] = None) -> bool:
        """Return True if an IN_PROGRESS record's lease has expired."""
        if rec.status != IdempotencyStatus.IN_PROGRESS or not rec.lease_expires_at:
            return False
        now = current_time or datetime.now(timezone.utc)
        try:
            exp = datetime.fromisoformat(rec.lease_expires_at)
            return now > exp
        except Exception:
            return False

    def try_acquire(
        self,
        key: str,
        workflow_id: str,
        step_id: str,
        run_id: Optional[str] = None,
        attempt: int = 1,
        owner_id: Optional[str] = None,
        lease_seconds: Optional[float] = None,
        current_time: Optional[datetime] = None,
    ) -> tuple[bool, Optional[IdempotencyRecord]]:
        """
        Attempt to mark a key IN_PROGRESS with an execution lease.
        Returns (True, new_record) if execution may proceed (including stale lease recovery),
        or (False, existing_record) if already COMPLETED or actively IN_PROGRESS.
        """
        with self._lock:
            now = current_time or datetime.now(timezone.utc)
            existing = self._records.get(key)
            if existing is not None:
                if existing.status == IdempotencyStatus.COMPLETED:
                    return False, existing
                if existing.status == IdempotencyStatus.IN_PROGRESS and not self.is_lease_expired(existing, now):
                    return False, existing

            ttl = lease_seconds if lease_seconds is not None else self.default_lease_seconds
            lease_exp = (now + timedelta(seconds=ttl)).isoformat()
            rec = IdempotencyRecord(
                idempotency_key=key,
                workflow_id=workflow_id,
                run_id=run_id,
                step_id=step_id,
                status=IdempotencyStatus.IN_PROGRESS,
                attempt=attempt,
                owner_id=owner_id or f"proc-{os.getpid()}-thr-{threading.get_ident()}",
                lease_expires_at=lease_exp,
                updated_at=now.isoformat(),
            )
            self._records[key] = rec
            return True, rec

    def recover_stale_in_progress(
        self,
        workflow_id: str,
        current_owner_id: Optional[str] = None,
        current_time: Optional[datetime] = None,
    ) -> List[IdempotencyRecord]:
        """
        Recover stale IN_PROGRESS records on checkpoint resume when their lease has expired
        or their owner_id differs from the restarted executor instance.
        Active records owned by the current live worker with valid leases are untouched.
        """
        with self._lock:
            now = current_time or datetime.now(timezone.utc)
            recovered: List[IdempotencyRecord] = []
            for key, rec in list(self._records.items()):
                if rec.workflow_id != workflow_id or rec.status != IdempotencyStatus.IN_PROGRESS:
                    continue
                lease_expired = self.is_lease_expired(rec, now)
                different_owner = bool(current_owner_id and rec.owner_id and rec.owner_id != current_owner_id)
                if lease_expired or different_owner:
                    updated = IdempotencyRecord(
                        idempotency_key=rec.idempotency_key,
                        workflow_id=rec.workflow_id,
                        run_id=rec.run_id,
                        step_id=rec.step_id,
                        status=IdempotencyStatus.FAILED,
                        attempt=rec.attempt,
                        owner_id=rec.owner_id,
                        lease_expires_at=None,
                        output=None,
                        error="Recovered from stale IN_PROGRESS execution after restart/lease expiry.",
                        updated_at=now.isoformat(),
                    )
                    self._records[key] = updated
                    recovered.append(updated)
            return recovered

    def mark_completed(
        self,
        key: str,
        workflow_id: str,
        step_id: str,
        output: Any = None,
        run_id: Optional[str] = None,
        attempt: int = 1,
    ) -> IdempotencyRecord:
        with self._lock:
            rec = IdempotencyRecord(
                idempotency_key=key,
                workflow_id=workflow_id,
                run_id=run_id,
                step_id=step_id,
                status=IdempotencyStatus.COMPLETED,
                attempt=attempt,
                output=output,
                error=None,
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            self._records[key] = rec
            return rec

    def mark_failed(
        self,
        key: str,
        workflow_id: str,
        step_id: str,
        error: str,
        run_id: Optional[str] = None,
        attempt: int = 1,
    ) -> IdempotencyRecord:
        with self._lock:
            rec = IdempotencyRecord(
                idempotency_key=key,
                workflow_id=workflow_id,
                run_id=run_id,
                step_id=step_id,
                status=IdempotencyStatus.FAILED,
                attempt=attempt,
                output=None,
                error=error,
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            self._records[key] = rec
            return rec

    def export_for_workflow(self, workflow_id: str) -> Dict[str, IdempotencyRecord]:
        with self._lock:
            return {
                k: v.model_copy(deep=True)
                for k, v in self._records.items()
                if v.workflow_id == workflow_id
            }

    def load_records(self, records: Dict[str, IdempotencyRecord]) -> None:
        with self._lock:
            for k, v in records.items():
                self._records[k] = v.model_copy(deep=True)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


class CheckpointStore:
    """Thread-safe, atomic JSON persistence store for WorkflowCheckpoint snapshots."""

    def __init__(self, checkpoint_dir: Optional[Path | str] = None):
        self.checkpoint_dir = Path(checkpoint_dir) if checkpoint_dir else DEFAULT_CHECKPOINT_DIR
        self._lock = threading.RLock()

    def _path_for(self, workflow_id: str) -> Path:
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in workflow_id)
        return self.checkpoint_dir / f"{safe_id}.checkpoint.json"

    def save(self, checkpoint: WorkflowCheckpoint) -> Path:
        """Atomically persist a WorkflowCheckpoint to disk."""
        with self._lock:
            self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
            target = self._path_for(checkpoint.workflow_id)
            tmp_path = target.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
            payload = checkpoint.model_dump()
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            _atomic_replace(tmp_path, target)
            return target

    def load(self, workflow_id: str) -> Optional[WorkflowCheckpoint]:
        """
        Load and validate the latest checkpoint for workflow_id.
        Returns None if no checkpoint exists; raises CheckpointError if corrupted or incompatible.
        """
        with self._lock:
            target = self._path_for(workflow_id)
            if not target.exists():
                return None
            try:
                with open(target, "r", encoding="utf-8") as f:
                    raw = json.load(f)
            except Exception as exc:
                raise CheckpointError(
                    f"Corrupted checkpoint file for workflow '{workflow_id}': {exc}"
                ) from exc

            if not isinstance(raw, dict):
                raise CheckpointError(
                    f"Invalid checkpoint payload for workflow '{workflow_id}': expected JSON object."
                )

            version = raw.get("version")
            if version != SUPPORTED_CHECKPOINT_VERSION:
                raise CheckpointError(
                    f"Incompatible checkpoint version {version!r} for workflow '{workflow_id}' "
                    f"(expected {SUPPORTED_CHECKPOINT_VERSION})."
                )

            try:
                ckpt = WorkflowCheckpoint(**raw)
            except Exception as exc:
                raise CheckpointError(
                    f"Incompatible or malformed checkpoint schema for workflow '{workflow_id}': {exc}"
                ) from exc

            if ckpt.workflow_id != workflow_id:
                raise CheckpointError(
                    f"Checkpoint workflow_id mismatch: expected '{workflow_id}', got '{ckpt.workflow_id}'."
                )
            return ckpt

    def delete(self, workflow_id: str) -> None:
        with self._lock:
            target = self._path_for(workflow_id)
            if target.exists():
                target.unlink()

    def clear(self) -> None:
        with self._lock:
            if not self.checkpoint_dir.exists():
                return
            for p in self.checkpoint_dir.glob("*.checkpoint.json"):
                p.unlink()


class ProposalStore:
    """Thread-safe, atomic JSON persistence store for ReasoningProposal records."""

    def __init__(self, proposal_dir: Optional[Path | str] = None):
        self.proposal_dir = Path(proposal_dir) if proposal_dir else DEFAULT_PROPOSAL_DIR
        self._lock = threading.RLock()

    def _path_for(self, proposal_id: str) -> Path:
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in proposal_id)
        return self.proposal_dir / f"{safe_id}.proposal.json"

    def save(self, proposal: ReasoningProposal) -> Path:
        """Atomically persist a ReasoningProposal to disk."""
        with self._lock:
            self.proposal_dir.mkdir(parents=True, exist_ok=True)
            target = self._path_for(proposal.proposal_id)
            tmp_path = target.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(proposal.model_dump(), f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            _atomic_replace(tmp_path, target)
            return target

    def load(self, proposal_id: str) -> Optional[ReasoningProposal]:
        """Load a ReasoningProposal by ID, or return None if not found."""
        with self._lock:
            target = self._path_for(proposal_id)
            if not target.exists():
                return None
            try:
                with open(target, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                return ReasoningProposal(**raw)
            except Exception as exc:
                raise ProposalError(f"Failed to load proposal '{proposal_id}': {exc}") from exc

    def list_all(self) -> List[ReasoningProposal]:
        """Return all persisted proposals sorted by creation timestamp descending."""
        with self._lock:
            if not self.proposal_dir.exists():
                return []
            items: List[ReasoningProposal] = []
            for p in self.proposal_dir.glob("*.proposal.json"):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        items.append(ReasoningProposal(**json.load(f)))
                except Exception:
                    continue
            items.sort(key=lambda x: x.created_at, reverse=True)
            return items

    def delete(self, proposal_id: str) -> None:
        with self._lock:
            target = self._path_for(proposal_id)
            if target.exists():
                target.unlink()

    def clear(self) -> None:
        with self._lock:
            if not self.proposal_dir.exists():
                return
            for p in self.proposal_dir.glob("*.proposal.json"):
                p.unlink()
            for p in self.proposal_dir.glob("*.approval.json"):
                p.unlink()

    def save_approval(self, req: ApprovalRequest) -> Path:
        """Atomically persist a proposal-bound ApprovalRequest to disk."""
        with self._lock:
            self.proposal_dir.mkdir(parents=True, exist_ok=True)
            safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in req.approval_id)
            target = self.proposal_dir / f"{safe_id}.approval.json"
            tmp_path = target.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(req.model_dump(), f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            _atomic_replace(tmp_path, target)
            return target

    def load_all_approvals(self) -> List[ApprovalRequest]:
        """Load all persisted proposal-bound ApprovalRequests from disk."""
        with self._lock:
            if not self.proposal_dir.exists():
                return []
            items: List[ApprovalRequest] = []
            for p in self.proposal_dir.glob("*.approval.json"):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        items.append(ApprovalRequest(**json.load(f)))
                except Exception:
                    continue
            return items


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
            _atomic_replace(tmp_path, self.state_file)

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
