"""Session lifecycle, idempotent command handling, mock routes, and SSE streaming."""
import asyncio
import json
import os
from typing import Any, Dict, List, Optional, Set
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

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

from src.core.idempotency import idempotency_manager
from src.models.error import openapi_error_responses
from src.models.session import (
    SessionCreateRequest,
    SessionEvent,
    SessionEventCreateRequest,
    SessionEventsResponse,
    SessionListResponse,
    SessionPauseRequest,
    SessionResponse,
    SessionResumeRequest,
    SessionState,
    SessionStopRequest,
    SessionTransitionRequest,
)
from src.repositories.session_repository import session_repository

router = APIRouter(prefix="/sessions", tags=["Sessions"])
session_pipeline = SessionWorkflowPipeline()


class ProcessTranscriptRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "transcript": "Check task status for audit",
                "granted_scopes": ["task:read", "report:write"],
                "task_id": "task-audit-101",
            }
        }
    )
    transcript: Optional[str] = None
    fixture_name: Optional[str] = None
    granted_scopes: Optional[List[str]] = Field(default_factory=lambda: ["task:read", "report:write"])
    ttl_seconds: Optional[int] = None
    task_id: str = "task-audit-101"


class ProposalDecisionRequest(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"comment": "Approved for mock execution"}})
    by: Optional[str] = None  # Ignored for authorization; server derives identity from auth context
    comment: Optional[str] = None


class ProposalExecuteRequest(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"granted_scopes": ["task:read", "report:write"]}})
    granted_scopes: Optional[List[str]] = Field(default_factory=lambda: ["task:read", "report:write"])


class MultiStepProposalRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "title": "Multi-step Session Workflow",
                "description": "Check task then generate report",
                "steps": [{"step_id": "s1", "tool_name": "mock_task_checker", "inputs": {"task_id": "t1"}}],
                "granted_scopes": ["task:read", "report:write"],
            }
        }
    )
    title: str = "Multi-step Session Workflow"
    description: str = ""
    steps: List[Dict[str, Any]]
    granted_scopes: Optional[List[str]] = Field(default_factory=lambda: ["task:read", "report:write"])
    ttl_seconds: Optional[int] = None
    workflow_id: Optional[str] = None

DEFAULT_STREAM_IDLE_TIMEOUT_SECONDS: float = 30.0


def _to_response(session) -> SessionResponse:
    """Converts a Session model to SessionResponse."""
    return SessionResponse(
        session_id=session.session_id,
        state=session.state,
        created_at=session.created_at,
        updated_at=session.updated_at,
        expires_at=getattr(session, "expires_at", None),
        metadata=session.metadata,
        events_count=len(session.events),
        events=session.events,
    )


def _format_sse(event: SessionEvent) -> str:
    """Formats a SessionEvent as an SSE data frame."""
    payload = json.dumps(event.model_dump())
    return f"id: {event.event_id}\nevent: {event.event_type}\ndata: {payload}\n\n"


@router.post(
    "",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new session",
    description="Initializes a session in the 'created' state with optional metadata and idempotency key support.",
    responses=openapi_error_responses(400, 409, 422),
)
async def create_session(
    request: Request,
    body: Optional[SessionCreateRequest] = None,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
):
    if not request.url.path.startswith("/api/v1"):
        user = await require_authenticated_user(request)
        if "session:write" not in user.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: '{user.identity}' does not have 'session:write' permission.",
            )
    req = body or SessionCreateRequest()
    key = idempotency_key or x_idempotency_key or getattr(request.state, "idempotency_key", None)
    correlation_id = getattr(request.state, "correlation_id", None)

    if key:
        body_dict = req.model_dump()
        req_hash = idempotency_manager.compute_request_hash(
            method=request.method,
            path=request.url.path,
            body=body_dict,
        )
        cached = idempotency_manager.check(key, req_hash)
        if cached is not None:
            cached_status, cached_data = cached
            return JSONResponse(status_code=cached_status, content=cached_data)

    try:
        session = session_repository.create(
            session_id=req.session_id,
            metadata=req.metadata,
            correlation_id=correlation_id,
        )
        resp = _to_response(session)

        if key:
            idempotency_manager.record(
                key=key,
                request_hash=req_hash,
                status_code=status.HTTP_201_CREATED,
                response_data=resp.model_dump(),
            )

        return resp
    except Exception:
        if key:
            idempotency_manager.cancel_in_flight(key)
        raise


@router.get(
    "/auth/me",
    summary="Verify current authenticated user identity and permissions",
    responses={
        200: {
            "description": "Authenticated user identity and permissions.",
            "content": {
                "application/json": {
                    "example": {
                        "username": "reviewer",
                        "identity": "Suhani A (local-reviewer)",
                        "role": "reviewer",
                        "permissions": ["proposal:approve", "session:read", "session:write"],
                    }
                }
            },
        },
        **openapi_error_responses(401),
    },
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
    responses=openapi_error_responses(422),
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
    responses=openapi_error_responses(404),
)
async def get_session(session_id: str) -> SessionResponse:
    """Retrieves session information. Returns 404 with typed error if not found."""
    session = session_repository.get(session_id)
    return _to_response(session)


@router.post(
    "/{session_id}/transition",
    response_model=SessionResponse,
    summary="Transition session state",
    description="Enforces lifecycle state machine transitions (created, active, paused, stopping, stopped, completed, failed, expired).",
    responses=openapi_error_responses(400, 404, 409, 422),
)
async def transition_session(
    session_id: str,
    req_body: SessionTransitionRequest,
    request: Request,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
):
    key = idempotency_key or x_idempotency_key or getattr(request.state, "idempotency_key", None)
    correlation_id = getattr(request.state, "correlation_id", None)

    if key:
        body_dict = req_body.model_dump()
        req_hash = idempotency_manager.compute_request_hash(
            method=request.method,
            path=request.url.path,
            body=body_dict,
        )
        cached = idempotency_manager.check(key, req_hash)
        if cached is not None:
            cached_status, cached_data = cached
            return JSONResponse(status_code=cached_status, content=cached_data)

    try:
        session = session_repository.transition(
            session_id=session_id,
            to_state=req_body.to_state,
            reason=req_body.reason,
            correlation_id=correlation_id,
        )
        resp = _to_response(session)

        if key:
            idempotency_manager.record(
                key=key,
                request_hash=req_hash,
                status_code=status.HTTP_200_OK,
                response_data=resp.model_dump(),
            )

        return resp
    except Exception:
        if key:
            idempotency_manager.cancel_in_flight(key)
        raise


@router.post(
    "/{session_id}/pause",
    response_model=SessionResponse,
    summary="Pause active session",
    description="Transitions an active session to paused state. Emits 'session_paused' event.",
    responses=openapi_error_responses(404, 409),
)
async def pause_session(
    session_id: str,
    request: Request,
    body: Optional[SessionPauseRequest] = None,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
):
    key = idempotency_key or x_idempotency_key or getattr(request.state, "idempotency_key", None)
    correlation_id = getattr(request.state, "correlation_id", None)
    req = body or SessionPauseRequest()

    if key:
        body_dict = req.model_dump()
        req_hash = idempotency_manager.compute_request_hash(
            method=request.method,
            path=request.url.path,
            body=body_dict,
        )
        cached = idempotency_manager.check(key, req_hash)
        if cached is not None:
            cached_status, cached_data = cached
            return JSONResponse(status_code=cached_status, content=cached_data)

    try:
        session = session_repository.pause(
            session_id=session_id,
            reason=req.reason,
            correlation_id=correlation_id,
        )
        resp = _to_response(session)

        if key:
            idempotency_manager.record(
                key=key,
                request_hash=req_hash,
                status_code=status.HTTP_200_OK,
                response_data=resp.model_dump(),
            )

        return resp
    except Exception:
        if key:
            idempotency_manager.cancel_in_flight(key)
        raise


@router.post(
    "/{session_id}/resume",
    response_model=SessionResponse,
    summary="Resume paused session",
    description="Transitions a paused session back to active state. Emits 'session_resumed' event.",
    responses=openapi_error_responses(404, 409),
)
async def resume_session(
    session_id: str,
    request: Request,
    body: Optional[SessionResumeRequest] = None,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
):
    key = idempotency_key or x_idempotency_key or getattr(request.state, "idempotency_key", None)
    correlation_id = getattr(request.state, "correlation_id", None)
    req = body or SessionResumeRequest()

    if key:
        body_dict = req.model_dump()
        req_hash = idempotency_manager.compute_request_hash(
            method=request.method,
            path=request.url.path,
            body=body_dict,
        )
        cached = idempotency_manager.check(key, req_hash)
        if cached is not None:
            cached_status, cached_data = cached
            return JSONResponse(status_code=cached_status, content=cached_data)

    try:
        session = session_repository.resume(
            session_id=session_id,
            reason=req.reason,
            correlation_id=correlation_id,
        )
        resp = _to_response(session)

        if key:
            idempotency_manager.record(
                key=key,
                request_hash=req_hash,
                status_code=status.HTTP_200_OK,
                response_data=resp.model_dump(),
            )

        return resp
    except Exception:
        if key:
            idempotency_manager.cancel_in_flight(key)
        raise


@router.post(
    "/{session_id}/stop",
    response_model=SessionResponse,
    summary="Stop session",
    description="Transitions session to terminal 'stopped' state. Emits 'session_stopped' event.",
    responses=openapi_error_responses(404, 409),
)
async def stop_session(
    session_id: str,
    request: Request,
    body: Optional[SessionStopRequest] = None,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
):
    key = idempotency_key or x_idempotency_key or getattr(request.state, "idempotency_key", None)
    correlation_id = getattr(request.state, "correlation_id", None)
    req = body or SessionStopRequest()

    if key:
        body_dict = req.model_dump()
        req_hash = idempotency_manager.compute_request_hash(
            method=request.method,
            path=request.url.path,
            body=body_dict,
        )
        cached = idempotency_manager.check(key, req_hash)
        if cached is not None:
            cached_status, cached_data = cached
            return JSONResponse(status_code=cached_status, content=cached_data)

    try:
        session = session_repository.stop(
            session_id=session_id,
            reason=req.reason,
            correlation_id=correlation_id,
        )
        resp = _to_response(session)

        if key:
            idempotency_manager.record(
                key=key,
                request_hash=req_hash,
                status_code=status.HTTP_200_OK,
                response_data=resp.model_dump(),
            )

        return resp
    except Exception:
        if key:
            idempotency_manager.cancel_in_flight(key)
        raise


@router.post(
    "/{session_id}/events",
    response_model=SessionEvent,
    status_code=status.HTTP_201_CREATED,
    summary="Record a mock event in session",
    description="Appends a mock event into the session event stream and broadcasts to active SSE subscribers.",
    responses=openapi_error_responses(400, 404, 409, 422),
)
async def record_session_event(
    session_id: str,
    request: Request,
    event_body: SessionEventCreateRequest,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
):
    key = idempotency_key or x_idempotency_key or getattr(request.state, "idempotency_key", None)
    correlation_id = getattr(request.state, "correlation_id", None)
    req_hash = None

    if key:
        body_dict = event_body.model_dump()
        req_hash = idempotency_manager.compute_request_hash(
            method=request.method,
            path=request.url.path,
            body=body_dict,
        )
        cached = idempotency_manager.check(key, req_hash)
        if cached is not None:
            cached_status, cached_data = cached
            return JSONResponse(status_code=cached_status, content=cached_data)

    try:
        ev = session_repository.add_event(
            session_id=session_id,
            event_type=event_body.event_type,
            payload=event_body.payload,
            correlation_id=correlation_id,
        )
        if key and req_hash:
            idempotency_manager.record(
                key=key,
                request_hash=req_hash,
                status_code=status.HTTP_201_CREATED,
                response_data=ev.model_dump(),
            )
        return ev
    except Exception:
        if key:
            idempotency_manager.cancel_in_flight(key)
        raise


@router.get(
    "/{session_id}/events",
    response_model=SessionEventsResponse,
    summary="Retrieve session events",
    description="Fetches ordered event history for a given session with optional pagination. If Accept header requests 'text/event-stream', streams events via SSE.",
    responses=openapi_error_responses(400, 401, 404, 422),
)
async def get_session_events(
    session_id: str,
    request: Request,
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    last_event_id_query: Optional[str] = Query(None, alias="last_event_id"),
    cursor: Optional[str] = Query(None, description="Event ID or sequence cursor for ordered replay"),
    limit: Optional[int] = Query(None, ge=1, le=1000, description="Max events to return"),
    offset: int = Query(0, ge=0, description="Number of events to skip"),
    timeout: Optional[float] = Query(None, ge=0.0, description="Idle timeout in seconds"),
    live: bool = Query(True, description="Whether to stream live events"),
    replay_only: bool = Query(False, description="Replay history only and close"),
):
    session = session_repository.get(session_id)
    accept_header = request.headers.get("accept", "")

    # If client explicitly requests text/event-stream on /events, serve as SSE
    if "text/event-stream" in accept_header:
        effective_reconnect_id = last_event_id or last_event_id_query or cursor
        return await _stream_session_events_helper(
            session_id=session_id,
            request=request,
            last_event_id=effective_reconnect_id,
            limit=limit,
            timeout=timeout,
            live=live,
            replay_only=replay_only,
        )

    if cursor is not None:
        sliced = session_repository.replay_events(session_id, cursor=cursor, limit=limit)
        return SessionEventsResponse(
            session_id=session.session_id,
            events_count=len(sliced),
            events=sliced,
        )

    all_events = session.events
    sliced = all_events[offset:]
    if limit is not None:
        sliced = sliced[:limit]

    return SessionEventsResponse(
        session_id=session.session_id,
        events_count=len(sliced),
        events=sliced,
    )


async def _stream_session_events_helper(
    session_id: str,
    request: Request,
    last_event_id: Optional[str] = None,
    limit: Optional[int] = None,
    timeout: Optional[float] = None,
    live: bool = True,
    replay_only: bool = False,
) -> StreamingResponse:
    """Internal helper for streaming session events via SSE with clean numeric parameters."""
    session = session_repository.get(session_id)

    # Safe numeric limit resolution (guard against Query objects or non-integers)
    effective_limit: Optional[int] = limit if isinstance(limit, int) else None
    if effective_limit is None and request.headers.get("X-Max-Events"):
        try:
            effective_limit = int(request.headers["X-Max-Events"])
        except ValueError:
            pass

    # Safe numeric timeout resolution (guard against Query objects or non-numbers)
    effective_timeout: Optional[float] = float(timeout) if isinstance(timeout, (int, float)) else None
    if effective_timeout is None and request.headers.get("X-Stream-Timeout"):
        try:
            effective_timeout = float(request.headers["X-Stream-Timeout"])
        except ValueError:
            pass
    if effective_timeout is None:
        env_timeout = os.getenv("STREAM_TIMEOUT_SECONDS")
        if env_timeout:
            try:
                effective_timeout = float(env_timeout)
            except ValueError:
                pass
    if effective_timeout is None:
        effective_timeout = DEFAULT_STREAM_IDLE_TIMEOUT_SECONDS

    # Determine historical events and atomic listener subscription
    reconnect_id = last_event_id if isinstance(last_event_id, str) else None
    is_terminal = session.state in session_repository.TERMINAL_STATES

    async def sse_event_generator():
        # Atomically subscribe to live events and fetch history to prevent race conditions
        queue = None
        if live and not replay_only and not is_terminal:
            queue, initial_events = session_repository.subscribe_with_history(session_id, reconnect_id)
        else:
            latest_session = session_repository.get(session_id)
            initial_events = list(latest_session.events)
            if reconnect_id:
                target = reconnect_id.strip()
                if target == "0":
                    pass
                else:
                    found_idx = next(
                        (i for i, ev in enumerate(initial_events) if ev.event_id == target or str(ev.sequence_number) == target),
                        None,
                    )
                    if found_idx is not None:
                        initial_events = initial_events[found_idx + 1 :]
                    elif target.isdigit():
                        seq_target = int(target)
                        initial_events = [ev for ev in initial_events if ev.sequence_number > seq_target]
                    else:
                        # Unknown Last-Event-ID fallback to all events
                        initial_events = list(latest_session.events)

        has_terminal_event = any(
            e.event_type in ("session_stopped", "session_expired", "session_completed", "session_failed")
            for e in initial_events
        )

        # Track highest sequence replayed/acknowledged so terminal fallback never re-sends earlier events
        # or skips live non-terminal events emitted right before session termination.
        if initial_events:
            last_sent_seq = max(e.sequence_number for e in initial_events)
        elif reconnect_id and reconnect_id.strip() != "0":
            target = reconnect_id.strip()
            snapshot = session_repository.get(session_id).events
            matched = next(
                (ev for ev in snapshot if ev.event_id == target or str(ev.sequence_number) == target),
                None,
            )
            if matched is not None:
                last_sent_seq = matched.sequence_number
            elif target.isdigit():
                last_sent_seq = int(target)
            else:
                last_sent_seq = 0
        else:
            last_sent_seq = 0

        sent_event_ids: Set[str] = set()
        yielded_count = 0

        try:
            # 1. Yield historical events
            for evt in initial_events:
                yield _format_sse(evt)
                sent_event_ids.add(evt.event_id)
                if evt.sequence_number > last_sent_seq:
                    last_sent_seq = evt.sequence_number
                yielded_count += 1

                if effective_limit is not None and yielded_count >= effective_limit:
                    return
                if evt.event_type in ("session_stopped", "session_expired", "session_completed", "session_failed"):
                    return

            # If terminal or replay-only requested, terminate stream cleanly
            if is_terminal or has_terminal_event or replay_only or not live or queue is None:
                return

            if effective_timeout is not None and effective_timeout <= 0.0:
                return

            # 2. Stream live events as they occur
            poll_interval = 0.2 if effective_timeout is None else min(0.2, max(0.01, effective_timeout))
            idle_elapsed = 0.0

            while True:
                # Note: Do NOT poll request.is_disconnected() here because BaseHTTPMiddleware
                # wrapped receive() can falsely report http.disconnect on GET StreamingResponses
                # right after initial replay frames, prematurely cutting off live transitions.
                # ASGI cancellation (CancelledError) and bounded effective_timeout handle cleanup.
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=poll_interval)
                    idle_elapsed = 0.0

                    if event.event_id in sent_event_ids:
                        continue
                    sent_event_ids.add(event.event_id)
                    if event.sequence_number > last_sent_seq:
                        last_sent_seq = event.sequence_number

                    yield _format_sse(event)
                    yielded_count += 1

                    if effective_limit is not None and yielded_count >= effective_limit:
                        break
                    if event.event_type in ("session_stopped", "session_expired", "session_completed", "session_failed"):
                        break

                except asyncio.TimeoutError:
                    idle_elapsed += poll_interval
                    try:
                        current_session = session_repository.get(session_id)
                        # Drain any queued items first and also catch up from session.events so
                        # cross-loop notifications can never be lost on active or terminal sessions.
                        while not queue.empty():
                            pending_evt = queue.get_nowait()
                            if pending_evt.event_id in sent_event_ids:
                                continue
                            sent_event_ids.add(pending_evt.event_id)
                            if pending_evt.sequence_number > last_sent_seq:
                                last_sent_seq = pending_evt.sequence_number
                            idle_elapsed = 0.0
                            yield _format_sse(pending_evt)
                            yielded_count += 1
                            if effective_limit is not None and yielded_count >= effective_limit:
                                return
                            if pending_evt.event_type in ("session_stopped", "session_expired", "session_completed", "session_failed"):
                                return

                        for trailing_evt in current_session.events:
                            if trailing_evt.sequence_number > last_sent_seq and trailing_evt.event_id not in sent_event_ids:
                                sent_event_ids.add(trailing_evt.event_id)
                                last_sent_seq = trailing_evt.sequence_number
                                idle_elapsed = 0.0
                                yield _format_sse(trailing_evt)
                                yielded_count += 1
                                if effective_limit is not None and yielded_count >= effective_limit:
                                    return
                                if trailing_evt.event_type in ("session_stopped", "session_expired", "session_completed", "session_failed"):
                                    return

                        if current_session.state in session_repository.TERMINAL_STATES:
                            await asyncio.sleep(0)
                            while not queue.empty():
                                pending_evt = queue.get_nowait()
                                if pending_evt.event_id in sent_event_ids:
                                    continue
                                sent_event_ids.add(pending_evt.event_id)
                                if pending_evt.sequence_number > last_sent_seq:
                                    last_sent_seq = pending_evt.sequence_number
                                yield _format_sse(pending_evt)
                                yielded_count += 1
                                if effective_limit is not None and yielded_count >= effective_limit:
                                    break
                            refreshed_session = session_repository.get(session_id)
                            for trailing_evt in refreshed_session.events:
                                if effective_limit is not None and yielded_count >= effective_limit:
                                    break
                                if trailing_evt.sequence_number > last_sent_seq and trailing_evt.event_id not in sent_event_ids:
                                    sent_event_ids.add(trailing_evt.event_id)
                                    last_sent_seq = trailing_evt.sequence_number
                                    yield _format_sse(trailing_evt)
                                    yielded_count += 1
                            break
                    except Exception:
                        break

                    if effective_timeout is not None and idle_elapsed >= effective_timeout:
                        break
                    continue

        except asyncio.CancelledError:
            pass
        finally:
            if queue is not None:
                session_repository.unsubscribe(session_id, queue)

    return StreamingResponse(
        sse_event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/{session_id}/events/stream",
    summary="Stream session events via Server-Sent Events (SSE)",
    description="Dedicated SSE stream endpoint. Streams historic events in sequence order, then streams real-time events as they occur. Supports reconnection via Last-Event-ID or cursor.",
    responses={
        200: {
            "description": "Server-Sent Events (text/event-stream) emitting SessionEvent frames.",
            "content": {
                "text/event-stream": {
                    "example": (
                        "id: evt-7a8b9c0d1e\n"
                        "event: session_created\n"
                        "data: {\"event_id\":\"evt-7a8b9c0d1e\",\"event_type\":\"session_created\","
                        "\"session_id\":\"session-a1b2c3d4\",\"sequence_number\":1,"
                        "\"payload\":{\"initial_state\":\"created\"}}\n\n"
                    )
                }
            },
        },
        **openapi_error_responses(401, 404, 422),
    },
)
async def stream_session_events(
    session_id: str,
    request: Request,
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    last_event_id_query: Optional[str] = Query(None, alias="last_event_id"),
    cursor: Optional[str] = Query(None, description="Alias for Last-Event-ID replay cursor"),
    limit: Optional[int] = Query(None, ge=1, description="Max events to stream before closing"),
    max_events: Optional[int] = Query(None, ge=1, description="Alias for limit: max events to stream"),
    timeout: Optional[float] = Query(None, ge=0.0, description="Idle timeout in seconds before closing stream"),
    idle_timeout: Optional[float] = Query(None, ge=0.0, description="Alias for timeout: idle seconds before closing stream"),
    live: bool = Query(True, description="Whether to continue listening for live events after history"),
    replay_only: bool = Query(False, description="Whether to only replay history and close"),
):
    effective_last_id = last_event_id or last_event_id_query or cursor
    effective_limit = limit if limit is not None else max_events
    effective_timeout = timeout if timeout is not None else idle_timeout

    return await _stream_session_events_helper(
        session_id=session_id,
        request=request,
        last_event_id=effective_last_id,
        limit=effective_limit,
        timeout=effective_timeout,
        live=live,
        replay_only=replay_only,
    )


@router.post(
    "/mock/quickstart",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Quickstart mock session",
    description="Creates a session, transitions it to 'active', and fires an initial mock voice transcription event.",
    responses=openapi_error_responses(400, 401, 422, 500),
)
async def quickstart_mock_session(request: Request) -> SessionResponse:
    correlation_id = getattr(request.state, "correlation_id", None)
    session = session_repository.create(
        metadata={"mock_flow": "quickstart", "client": "ai-copilot-mock-client"},
        correlation_id=correlation_id,
    )
    session = session_repository.transition(
        session_id=session.session_id,
        to_state=SessionState.ACTIVE,
        reason="Mock user speech initiated",
        correlation_id=correlation_id,
    )
    session_repository.add_event(
        session_id=session.session_id,
        event_type="mock_voice_transcript",
        payload={
            "transcript": "Explain this python error in my terminal",
            "confidence": 0.98,
            "language": "en",
        },
        correlation_id=correlation_id,
    )
    updated_session = session_repository.get(session.session_id)
    return _to_response(updated_session)


@router.post(
    "/{session_id}/process-transcript",
    status_code=status.HTTP_201_CREATED,
    summary="Process session transcript through reasoning and proposal adapter",
    responses={
        201: {
            "description": "Transcript processed and proposal created.",
            "content": {"application/json": {"example": {"proposal": {"proposal_id": "prop-1234", "status": "pending"}}}},
        },
        **openapi_error_responses(401, 403, 404, 422),
    },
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
    responses={
        201: {
            "description": "Multi-step proposal created.",
            "content": {"application/json": {"example": {"proposal_id": "prop-1234", "status": "pending"}}},
        },
        **openapi_error_responses(401, 403, 404, 422),
    },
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
    responses={
        200: {
            "description": "Proposal approved.",
            "content": {"application/json": {"example": {"proposal_id": "prop-1234", "status": "approved"}}},
        },
        **openapi_error_responses(401, 403, 404, 409, 422),
    },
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
    responses={
        200: {
            "description": "Proposal rejected.",
            "content": {"application/json": {"example": {"proposal_id": "prop-1234", "status": "rejected"}}},
        },
        **openapi_error_responses(401, 403, 404, 409, 422),
    },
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
    responses={
        200: {
            "description": "Approved proposal executed.",
            "content": {"application/json": {"example": {"proposal_id": "prop-1234", "final_state": "succeeded"}}},
        },
        **openapi_error_responses(401, 403, 404, 409, 422),
    },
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
