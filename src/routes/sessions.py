"""Session lifecycle and mock route handlers."""
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from agentic_workflow.approval_policy import (
    ApprovalAlreadyResolvedError,
    ApprovalExpiredError,
    ApprovalNotFoundError,
    ExecutionBlockedError,
)
from agentic_workflow.proposals import ProposalNotFoundError, SessionOwnershipError
from agentic_workflow.schemas import PlanValidationError, ProposalError, ProposalModificationError
from agentic_workflow.session_pipeline import SessionWorkflowPipeline

from src.core.auth import AuthenticatedUser, require_authenticated_user, require_permission

from src.models.session import (
    SessionCreateRequest,
    SessionEvent,
    SessionEventCreateRequest,
    SessionListResponse,
    SessionResponse,
    SessionState,
    SessionTransitionRequest,
)
from src.repositories.session_repository import session_repository

router = APIRouter(prefix="/sessions", tags=["Sessions"])
session_pipeline = SessionWorkflowPipeline()


class ProcessTranscriptRequest(BaseModel):
    transcript: Optional[str] = None
    fixture_name: Optional[str] = None
    granted_scopes: Optional[List[str]] = Field(default_factory=lambda: ["task:read", "report:write"])
    ttl_seconds: Optional[int] = None
    task_id: str = "task-audit-101"


class ProposalDecisionRequest(BaseModel):
    by: Optional[str] = None  # Ignored for authorization; server derives identity from auth context
    comment: Optional[str] = None


class ProposalExecuteRequest(BaseModel):
    granted_scopes: Optional[List[str]] = Field(default_factory=lambda: ["task:read", "report:write"])


class MultiStepProposalRequest(BaseModel):
    title: str = "Multi-step Session Workflow"
    description: str = ""
    steps: List[Dict[str, Any]]
    granted_scopes: Optional[List[str]] = Field(default_factory=lambda: ["task:read", "report:write"])
    ttl_seconds: Optional[int] = None
    workflow_id: Optional[str] = None


def _to_response(session) -> SessionResponse:
    """Converts a Session model to SessionResponse."""
    return SessionResponse(
        session_id=session.session_id,
        state=session.state,
        created_at=session.created_at,
        updated_at=session.updated_at,
        metadata=session.metadata,
        events_count=len(session.events),
        events=session.events,
    )


@router.post(
    "",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new session",
    description="Initializes a session in the 'created' state with optional metadata.",
)
async def create_session(
    request: Optional[SessionCreateRequest] = None,
    _user: AuthenticatedUser = Depends(require_permission("session:write")),
) -> SessionResponse:
    """Creates a new session in the in-memory repository."""
    req = request or SessionCreateRequest()
    session = session_repository.create(
        session_id=req.session_id,
        metadata=req.metadata,
    )
    return _to_response(session)


@router.get(
    "/auth/me",
    summary="Verify current authenticated user identity and permissions",
)
async def get_authenticated_me(
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> Dict[str, Any]:
    """Return verified user identity and permissions without exposing credentials."""
    return {
        "username": current_user.username,
        "identity": current_user.identity,
        "role": current_user.role,
        "permissions": sorted(current_user.permissions),
    }


@router.get(
    "",
    response_model=SessionListResponse,
    summary="List all sessions",
    description="Retrieves all sessions currently held in the in-memory repository.",
)
async def list_sessions(
    state: Optional[SessionState] = Query(default=None, description="Filter sessions by state"),
) -> SessionListResponse:
    """Lists in-memory sessions with optional state filtering."""
    sessions = session_repository.list_all()
    if state:
        sessions = [s for s in sessions if s.state == state]
    return SessionListResponse(
        total=len(sessions),
        sessions=[_to_response(s) for s in sessions],
    )


@router.get(
    "/{session_id}",
    response_model=SessionResponse,
    summary="Retrieve session information",
    description="Fetches state, metadata, and event history for a given session ID.",
)
async def get_session(session_id: str) -> SessionResponse:
    """Retrieves session information. Returns 404 with typed error if not found."""
    session = session_repository.get(session_id)
    return _to_response(session)


@router.post(
    "/{session_id}/transition",
    response_model=SessionResponse,
    summary="Transition session state",
    description="Enforces lifecycle state machine transitions (created, active, paused, stopping, completed, failed, expired).",
)
async def transition_session(
    session_id: str,
    request: SessionTransitionRequest,
) -> SessionResponse:
    """Transitions a session's state adhering to enforced transition rules."""
    session = session_repository.transition(
        session_id=session_id,
        to_state=request.to_state,
        reason=request.reason,
    )
    return _to_response(session)


@router.post(
    "/{session_id}/events",
    response_model=SessionEvent,
    status_code=status.HTTP_201_CREATED,
    summary="Record a mock event in session",
    description="Appends a mock event (e.g. voice_transcription, agent_plan) into the session event stream.",
)
async def record_session_event(
    session_id: str,
    request: SessionEventCreateRequest,
) -> SessionEvent:
    """Records an event in the session event log."""
    return session_repository.add_event(
        session_id=session_id,
        event_type=request.event_type,
        payload=request.payload,
    )


@router.post(
    "/mock/quickstart",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Quickstart mock session",
    description="Creates a session, transitions it to 'active', and fires an initial mock voice transcription event.",
)
async def quickstart_mock_session() -> SessionResponse:
    """Demo route to showcase an end-to-end mock session flow in a single call."""
    session = session_repository.create(
        metadata={"mock_flow": "quickstart", "client": "ai-copilot-mock-client"}
    )
    session = session_repository.transition(
        session_id=session.session_id,
        to_state=SessionState.ACTIVE,
        reason="Mock user speech initiated",
    )
    session_repository.add_event(
        session_id=session.session_id,
        event_type="mock_voice_transcript",
        payload={
            "transcript": "Explain this python error in my terminal",
            "confidence": 0.98,
            "language": "en",
        },
    )
    updated_session = session_repository.get(session.session_id)
    return _to_response(updated_session)


@router.post(
    "/{session_id}/process-transcript",
    status_code=status.HTTP_201_CREATED,
    summary="Process session transcript through reasoning and proposal adapter",
)
async def process_session_transcript(
    session_id: str,
    request: ProcessTranscriptRequest,
    _user: AuthenticatedUser = Depends(require_permission("session:write")),
) -> Dict[str, Any]:
    try:
        return session_pipeline.process_session_transcript(
            session_id=session_id,
            transcript=request.transcript,
            fixture_name=request.fixture_name,
            granted_scopes=request.granted_scopes,
            ttl_seconds=request.ttl_seconds,
            task_id=request.task_id,
        )
    except (PlanValidationError, ProposalError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post(
    "/{session_id}/proposals/multi-step",
    status_code=status.HTTP_201_CREATED,
    summary="Create a multi-step workflow proposal owned by the session",
)
async def create_multi_step_session_proposal(
    session_id: str,
    request: MultiStepProposalRequest,
    _user: AuthenticatedUser = Depends(require_permission("session:write")),
) -> Dict[str, Any]:
    try:
        prop = session_pipeline.create_session_workflow_proposal(
            session_id=session_id,
            steps=request.steps,
            title=request.title,
            description=request.description,
            granted_scopes=request.granted_scopes,
            ttl_seconds=request.ttl_seconds,
            workflow_id=request.workflow_id,
        )
        return prop.model_dump()
    except (PlanValidationError, ProposalError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post(
    "/{session_id}/proposals/{proposal_id}/approve",
    summary="Approve a session proposal",
)
async def approve_session_proposal(
    session_id: str,
    proposal_id: str,
    request: ProposalDecisionRequest,
    current_user: AuthenticatedUser = Depends(require_permission("proposal:approve")),
) -> Dict[str, Any]:
    try:
        prop = session_pipeline.approve_session_proposal(
            session_id=session_id,
            proposal_id=proposal_id,
            by=current_user.identity,
            comment=request.comment,
        )
        return prop.model_dump()
    except SessionOwnershipError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (ApprovalExpiredError, ApprovalAlreadyResolvedError, ApprovalNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "/{session_id}/proposals/{proposal_id}/reject",
    summary="Reject a session proposal",
)
async def reject_session_proposal(
    session_id: str,
    proposal_id: str,
    request: ProposalDecisionRequest,
    current_user: AuthenticatedUser = Depends(require_permission("proposal:reject")),
) -> Dict[str, Any]:
    try:
        prop = session_pipeline.reject_session_proposal(
            session_id=session_id,
            proposal_id=proposal_id,
            by=current_user.identity,
            comment=request.comment,
        )
        return prop.model_dump()
    except SessionOwnershipError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (ApprovalExpiredError, ApprovalAlreadyResolvedError, ApprovalNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "/{session_id}/proposals/{proposal_id}/execute",
    summary="Execute an approved session proposal",
)
async def execute_session_proposal(
    session_id: str,
    proposal_id: str,
    request: ProposalExecuteRequest,
    _current_user: AuthenticatedUser = Depends(require_permission("proposal:execute")),
) -> Dict[str, Any]:
    try:
        return session_pipeline.execute_session_proposal(
            session_id=session_id,
            proposal_id=proposal_id,
            granted_scopes=request.granted_scopes,
        )
    except SessionOwnershipError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (ProposalModificationError, ApprovalExpiredError, ExecutionBlockedError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PlanValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
