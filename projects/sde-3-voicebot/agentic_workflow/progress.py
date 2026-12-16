"""
Workflow and Step-Level Progress Event Emitter — Week 3 (Days 17–18).

Provides a decoupled callback/observer mechanism for workflow and step progress
updates. Listener failures are isolated so they never alter workflow execution.
"""

from __future__ import annotations

import threading
from typing import Callable, List, Optional

from agentic_workflow.schemas import ProgressEvent, StepStatus, WorkflowPlan

ProgressListener = Callable[[ProgressEvent], None]


class ProgressEmitter:
    """Thread-safe emitter and collector for workflow/step ProgressEvents."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._listeners: List[ProgressListener] = []
        self._events: List[ProgressEvent] = []

    def subscribe(self, listener: ProgressListener) -> None:
        """Register a listener callback to receive ProgressEvents."""
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def unsubscribe(self, listener: ProgressListener) -> None:
        """Unregister a previously subscribed listener."""
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def emit(self, event: ProgressEvent) -> None:
        """Record a ProgressEvent and notify listeners safely."""
        with self._lock:
            self._events.append(event)
            listeners = list(self._listeners)

        for listener in listeners:
            try:
                listener(event)
            except Exception:
                # Listener failures must never corrupt or abort workflow execution.
                continue

    def get_events(self, workflow_id: Optional[str] = None) -> List[ProgressEvent]:
        """Return collected ProgressEvents (optionally filtered by workflow_id)."""
        with self._lock:
            if workflow_id is None:
                return list(self._events)
            return [e for e in self._events if e.workflow_id == workflow_id]

    def clear(self) -> None:
        """Clear recorded events (preserves subscribed listeners unless removed)."""
        with self._lock:
            self._events.clear()


def build_progress_event(
    plan: WorkflowPlan,
    event_type: str,
    status: str,
    step_id: Optional[str] = None,
    message: str = "",
) -> ProgressEvent:
    """Construct a ProgressEvent with accurate completed/total counts and percentage."""
    total_steps = len(plan.steps)
    completed_steps = sum(1 for s in plan.steps if s.status == StepStatus.COMPLETED)
    pct = round((completed_steps / total_steps) * 100.0, 2) if total_steps > 0 else 0.0
    return ProgressEvent(
        workflow_id=plan.workflow_id,
        run_id=getattr(plan, "run_id", None),
        step_id=step_id,
        event_type=event_type,
        status=status,
        completed_steps=completed_steps,
        total_steps=total_steps,
        progress_percent=pct,
        message=message,
    )
