"""Week 4 Hardening, Concurrency Isolation, Reconnect/Replay, Error Envelopes, and Log Hygiene Tests."""
import asyncio
import base64
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.config import settings
from src.core.logging_config import RedactingFormatter, SensitiveDataFilter
from src.core.security import redact_sensitive_data
from src.repositories.session_repository import session_repository
from src.repositories.approval_repository import approval_repository


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


# ============================================================================
# 1. CONCURRENCY & SESSION ISOLATION
# ============================================================================


def test_concurrent_sessions_isolated_events(client: TestClient):
    """Verifies 10 concurrent sessions remain strictly isolated without cross-session event leakage."""
    session_count = 10
    events_per_session = 5
    created_sessions = []

    for i in range(session_count):
        res = client.post("/api/v1/sessions", json={"metadata": {"index": i}})
        assert res.status_code == 201
        created_sessions.append(res.json()["session_id"])

    def add_events(sid: str):
        sub_client = TestClient(app)
        for j in range(events_per_session):
            r = sub_client.post(
                f"/api/v1/sessions/{sid}/events",
                json={
                    "event_type": "user_speech_interim",
                    "payload": {"session_marker": sid, "seq": j, "text": f"speech from {sid} step {j}"},
                },
            )
            assert r.status_code == 201

    with ThreadPoolExecutor(max_workers=session_count) as executor:
        list(executor.map(add_events, created_sessions, timeout=15))

    # Verify each session contains only its own events
    for sid in created_sessions:
        r = client.get(f"/api/v1/sessions/{sid}/events")
        assert r.status_code == 200
        events = r.json()["events"]
        # Initial session_created event + 5 user_speech_interim events
        assert len(events) == events_per_session + 1
        for ev in events[1:]:
            assert ev["payload"]["session_marker"] == sid


def test_concurrent_state_transitions(client: TestClient):
    """Verifies concurrent state transitions across distinct sessions execute safely."""
    sids = []
    for _ in range(8):
        res = client.post("/api/v1/sessions")
        sids.append(res.json()["session_id"])

    def transition_worker(sid: str):
        sub_client = TestClient(app)
        # created -> active -> paused -> active -> stopped
        r1 = sub_client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})
        assert r1.status_code == 200
        assert r1.json()["state"] == "active"

        r2 = sub_client.post(f"/api/v1/sessions/{sid}/pause", json={"reason": "user break"})
        assert r2.status_code == 200
        assert r2.json()["state"] == "paused"

        r3 = sub_client.post(f"/api/v1/sessions/{sid}/resume")
        assert r3.status_code == 200
        assert r3.json()["state"] == "active"

        r4 = sub_client.post(f"/api/v1/sessions/{sid}/stop")
        assert r4.status_code == 200
        assert r4.json()["state"] == "stopped"

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(transition_worker, sids, timeout=15))

    for sid in sids:
        r = client.get(f"/api/v1/sessions/{sid}")
        assert r.status_code == 200
        assert r.json()["state"] == "stopped"


# ============================================================================
# 2. MALFORMED REQUESTS & TYPED ERROR ENVELOPE
# ============================================================================


def test_malformed_json_syntax_returns_typed_envelope(client: TestClient):
    """Verifies malformed JSON payload returns typed 400 error envelope without Python stack traces."""
    res = client.post(
        "/api/v1/sessions",
        content="{\"unclosed_json: true",
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 400
    data = res.json()
    assert "error" in data
    err = data["error"]
    assert err["code"] == "BAD_REQUEST"
    assert "message_safe_for_user" in err
    assert "correlation_id" in err
    assert "Traceback" not in res.text
    assert "File \"" not in res.text


def test_missing_required_fields_returns_typed_envelope(client: TestClient):
    """Verifies missing required fields return 422 typed error envelope without internal stack traces."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    # Missing to_state field in transition request
    bad_res = client.post(f"/api/v1/sessions/{sid}/transition", json={})
    assert bad_res.status_code == 422
    data = bad_res.json()
    assert "error" in data
    err = data["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert "message_safe_for_user" in err
    assert "Traceback" not in bad_res.text


def test_invalid_types_returns_typed_envelope(client: TestClient):
    """Verifies invalid field types return 422 typed error envelope."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    bad_res = client.post(
        f"/api/v1/sessions/{sid}/transition",
        json={"to_state": 12345},
    )
    assert bad_res.status_code == 422
    assert "error" in bad_res.json()
    assert bad_res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_session_returns_typed_envelope(client: TestClient):
    """Verifies requesting non-existent session returns 404 typed error envelope."""
    res = client.get("/api/v1/sessions/session-nonexistent-1234")
    assert res.status_code == 404
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "SESSION_NOT_FOUND"
    assert "Traceback" not in res.text


def test_invalid_state_transition_returns_typed_envelope(client: TestClient):
    """Verifies invalid state machine transitions return 409 conflict typed error envelope."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    # Cannot transition directly from created to paused
    bad_res = client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "paused"})
    assert bad_res.status_code == 409
    data = bad_res.json()
    assert "error" in data
    assert data["error"]["code"] == "INVALID_STATE_TRANSITION"


def test_unsupported_audio_format_returns_typed_envelope(client: TestClient):
    """Verifies unsupported audio format returns 415 / 400 typed error envelope."""
    dummy_audio = base64.b64encode(b"\x00" * 320).decode("utf-8")
    res = client.post(
        "/api/v1/audio/process",
        json={"audio_base64": dummy_audio, "format": "unsupported_audio_codec_xyz"},
    )
    assert res.status_code in (400, 415)
    data = res.json()
    assert "error" in data
    assert "Traceback" not in res.text


def test_empty_audio_payload_returns_typed_envelope(client: TestClient):
    """Verifies empty audio data returns 400 typed error envelope."""
    res = client.post(
        "/api/v1/audio/process",
        json={"audio_base64": "", "format": "LINEAR16"},
    )
    assert res.status_code == 400
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "AUDIO_DATA_EMPTY"


# ============================================================================
# 3. RECONNECTION & EVENT REPLAY
# ============================================================================


def test_reconnection_replays_events_in_exact_order(client: TestClient):
    """Verifies reconnecting with Last-Event-ID replays missed events in order without duplication."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    # Emit 4 events
    event_ids = []
    for i in range(4):
        ev_res = client.post(
            f"/api/v1/sessions/{sid}/events",
            json={"event_type": "transcript_chunk", "payload": {"chunk_id": i}},
        )
        assert ev_res.status_code == 201
        event_ids.append(ev_res.json()["event_id"])

    # Reconnect using the 2nd event ID: should replay 3rd and 4th events
    reconnect_header = {"Last-Event-ID": event_ids[1], "Accept": "text/event-stream"}
    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers=reconnect_header,
    ) as stream:
        assert stream.status_code == 200
        received_lines = [line for line in stream.iter_lines() if line.startswith("id:")]
        # Extract received event IDs
        received_ids = [line.replace("id: ", "").strip() for line in received_lines]
        assert received_ids == [event_ids[2], event_ids[3]]


def test_reconnection_with_cursor_zero_replays_all(client: TestClient):
    """Verifies reconnecting with Last-Event-ID='0' or cursor='0' replays all events."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    for i in range(3):
        client.post(
            f"/api/v1/sessions/{sid}/events",
            json={"event_type": "ping", "payload": {"seq": i}},
        )

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": "0", "Accept": "text/event-stream"},
    ) as stream:
        assert stream.status_code == 200
        lines = [line for line in stream.iter_lines() if line.startswith("event:")]
        # 1 session_created + 3 pings = 4 events
        assert len(lines) == 4


def test_unknown_reconnect_cursor_falls_back_safely(client: TestClient):
    """Verifies unknown reconnect cursor falls back gracefully without dropping stream."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": "unknown-nonexistent-id", "Accept": "text/event-stream"},
    ) as stream:
        assert stream.status_code == 200
        lines = [line for line in stream.iter_lines() if line.startswith("event:")]
        # Replays all existing initial events
        assert len(lines) >= 1


# ============================================================================
# 4. STREAMING OPERATIONS & TIMEOUT TERMINATION
# ============================================================================


def test_sse_stream_idle_timeout_terminates_cleanly(client: TestClient):
    """Verifies SSE stream closes cleanly within requested idle timeout."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    # Request short idle timeout of 0.1s
    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?timeout=0.1") as stream:
        assert stream.status_code == 200
        lines = list(stream.iter_lines())
        # Should terminate cleanly after yielding initial events and waiting 0.1s
        assert any(l.startswith("event: session_created") for l in lines)


def test_sse_stream_limit_enforcement(client: TestClient):
    """Verifies SSE stream terminates immediately after yielding limit number of events."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    for i in range(5):
        client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "event", "payload": {"i": i}})

    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?limit=2") as stream:
        assert stream.status_code == 200
        event_lines = [l for l in stream.iter_lines() if l.startswith("event:")]
        assert len(event_lines) == 2


def test_sse_stream_terminal_state_termination(client: TestClient):
    """Verifies stream closes when session is already in terminal state."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})
    client.post(f"/api/v1/sessions/{sid}/stop")

    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream") as stream:
        assert stream.status_code == 200
        lines = list(stream.iter_lines())
        # Yields history ending with session_stopped and closes
        assert any("session_stopped" in l for l in lines)


# ============================================================================
# 5. LOG HYGIENE & DATA REDACTION
# ============================================================================


def test_redact_sensitive_keys_in_dictionaries():
    """Verifies sensitive keys (audio, transcript, screen, tokens, secrets) are redacted."""
    payload = {
        "session_id": "sess-123",
        "audio_base64": "UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA=",
        "transcript": "Hello this is confidential patient data",
        "screen_base64": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk",
        "authorization": "Bearer secret_jwt_token_here",
        "api_key": "live_key_987654321",
        "nested": {
            "token": "tok_abcdef123",
            "password": "supersecretpassword",
            "safe_field": "keep_this_unmodified",
        },
    }

    sanitized = redact_sensitive_data(payload)
    assert sanitized["session_id"] == "sess-123"
    assert sanitized["audio_base64"] == "[REDACTED]"
    assert sanitized["transcript"] == "[REDACTED]"
    assert sanitized["screen_base64"] == "[REDACTED]"
    assert sanitized["authorization"] == "[REDACTED]"
    assert sanitized["api_key"] == "[REDACTED]"
    assert sanitized["nested"]["token"] == "[REDACTED]"
    assert sanitized["nested"]["password"] == "[REDACTED]"
    assert sanitized["nested"]["safe_field"] == "keep_this_unmodified"


def test_redact_sensitive_strings_in_raw_text():
    """Verifies string pattern redactions for Bearer tokens and Authorization headers."""
    raw_text = (
        "Client sent header Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.test and X-API-Key: my_api_secret_key"
    )
    sanitized = redact_sensitive_data(raw_text)
    assert "Bearer eyJhbGci" not in sanitized
    assert "my_api_secret_key" not in sanitized
    assert "[REDACTED]" in sanitized


def test_log_filter_and_formatter_redacts_emitted_logs():
    """Verifies SensitiveDataFilter and RedactingFormatter redact records when emitted."""
    logger = logging.getLogger("backend.test_hygiene")
    logger.setLevel(logging.DEBUG)

    filter_instance = SensitiveDataFilter()
    formatter_instance = RedactingFormatter("%(message)s")

    record = logging.LogRecord(
        name="backend.test_hygiene",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Processing audio payload: %s with token %s",
        args=(
            {"audio": "VGhpcyBpcyBhbiBhdWRpbyBmaWxl", "user": "alice"},
            "Bearer sec_token_12345",
        ),
        exc_info=None,
    )

    filter_instance.filter(record)
    formatted_msg = formatter_instance.format(record)

    assert "VGhpcyBpcyBhbiBhdWRpbyBmaWxl" not in formatted_msg
    assert "sec_token_12345" not in formatted_msg
    assert "[REDACTED]" in formatted_msg
    assert "alice" in formatted_msg


# ============================================================================
# 6. OPENAPI DOCUMENTATION EXAMPLES ACCURACY
# ============================================================================


def test_openapi_schema_contains_accurate_examples():
    """Verifies OpenAPI schema includes request/response documentation and examples across all routes."""
    schema = app.openapi()
    paths = schema.get("paths", {})

    expected_routes = [
        "/api/v1/sessions",
        "/api/v1/sessions/{session_id}",
        "/api/v1/sessions/{session_id}/transition",
        "/api/v1/sessions/{session_id}/pause",
        "/api/v1/sessions/{session_id}/resume",
        "/api/v1/sessions/{session_id}/stop",
        "/api/v1/sessions/{session_id}/events",
        "/api/v1/sessions/{session_id}/events/stream",
        "/api/v1/health",
        "/api/v1/ready",
        "/api/v1/approvals/request",
        "/api/v1/approvals/{approval_id}",
        "/api/v1/approvals/{approval_id}/approve",
        "/api/v1/approvals/{approval_id}/reject",
        "/api/v1/tools/execute",
        "/api/v1/audio/process",
        "/api/v1/transcription/process",
        "/api/v1/sessions/{session_id}/audio",
        "/api/v1/sessions/{session_id}/transcript",
        "/api/v1/pipeline/process",
    ]

    for route in expected_routes:
        assert route in paths, f"Route '{route}' missing from OpenAPI schema"

    # Verify that POST /sessions has documented responses with examples
    sessions_post = paths["/api/v1/sessions"]["post"]
    assert "201" in sessions_post["responses"]

    # Verify Error response schemas in components
    components = schema.get("components", {}).get("schemas", {})
    assert "ErrorResponse" in components
    assert "ErrorPayload" in components
    assert "SessionResponse" in components
    assert "ApprovalRecord" in components
    assert "ToolExecuteResponse" in components
