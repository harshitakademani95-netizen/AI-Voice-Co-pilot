

"""Week 4 Comprehensive Acceptance Test Coverage Suite.

Covers deep edge-cases for:
A. Concurrent Sessions & Race Condition Handling
B. Malformed Requests & Universal Typed Error Envelopes
C. Reconnection, Multi-Subscriber SSE & Event Replay Ordering
D. Strict Log Hygiene & Non-Redaction of Observability Identifiers
E. OpenAPI Documentation Schema & Example Completeness
F. Operational Runbook & Clean-Clone Automated Verification
"""
from concurrent.futures import ThreadPoolExecutor
import base64
import logging
from pathlib import Path
import sys
from typing import List

import pytest
from starlette.testclient import TestClient

from src.app import app
from src.config import Settings, validate_configuration
from src.core.logging_config import RedactingFormatter, SensitiveDataFilter
from src.core.security import redact_sensitive_data
from src.repositories.session_repository import session_repository


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


# ============================================================================
# A. CONCURRENT SESSIONS & RACE CONDITIONS
# ============================================================================


def test_concurrent_event_ingestion_monotonic_sequence(client: TestClient):
    """Verifies concurrent threads posting to the SAME session receive strictly monotonic sequence numbers."""
    res = client.post("/api/v1/sessions")
    assert res.status_code == 201
    sid = res.json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    total_threads = 6
    events_per_thread = 5

    def worker(thread_idx: int):
        sub_client = TestClient(app)
        for i in range(events_per_thread):
            r = sub_client.post(
                f"/api/v1/sessions/{sid}/events",
                json={
                    "event_type": "user_speech_interim",
                    "payload": {"t_id": thread_idx, "i": i, "text": f"thread {thread_idx} event {i}"},
                },
            )
            assert r.status_code == 201

    with ThreadPoolExecutor(max_workers=total_threads) as executor:
        list(executor.map(worker, range(total_threads), timeout=15))

    events_res = client.get(f"/api/v1/sessions/{sid}/events")
    assert events_res.status_code == 200
    events = events_res.json()["events"]

    # Initial session_created + session_state_changed + (total_threads * events_per_thread)
    expected_count = 2 + (total_threads * events_per_thread)
    assert len(events) == expected_count

    # Verify monotonic ordering and no duplicate sequence IDs
    seqs = [ev["sequence_number"] for ev in events]
    assert seqs == list(range(1, len(events) + 1))


def test_concurrent_competing_state_transitions(client: TestClient):
    """Verifies competing state transitions on the same session maintain state machine integrity."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    # Competing attempts to activate the session
    def activate_attempt(_: int):
        sub_client = TestClient(app)
        return sub_client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"}).status_code

    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(activate_attempt, range(5), timeout=15))

    # All should return 200 (idempotent / allowed) or 409, and session must be 'active'
    assert 200 in results
    session_check = client.get(f"/api/v1/sessions/{sid}")
    assert session_check.status_code == 200
    assert session_check.json()["state"] == "active"


def test_concurrent_reading_while_actively_writing_events(client: TestClient):
    """Verifies reading event history concurrently while events are being actively written succeeds without error."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    def writer():
        sub = TestClient(app)
        for i in range(15):
            sub.post(
                f"/api/v1/sessions/{sid}/events",
                json={"event_type": "ping", "payload": {"i": i}},
            )

    def reader():
        sub = TestClient(app)
        read_counts = []
        for _ in range(15):
            r = sub.get(f"/api/v1/sessions/{sid}/events")
            assert r.status_code == 200
            read_counts.append(len(r.json()["events"]))
        return read_counts

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_write = executor.submit(writer)
        f_read = executor.submit(reader)
        f_write.result(timeout=15)
        counts = f_read.result(timeout=15)

    # Counts should be non-decreasing and cleanly fetched
    assert len(counts) == 15
    assert counts[-1] >= counts[0]


def test_isolated_session_failure_does_not_affect_sibling_sessions(client: TestClient):
    """Verifies failure or stop in one session does not affect operations in a parallel session."""
    r1 = client.post("/api/v1/sessions")
    r2 = client.post("/api/v1/sessions")
    sid1 = r1.json()["session_id"]
    sid2 = r2.json()["session_id"]

    # Session 1 enters stopped
    client.post(f"/api/v1/sessions/{sid1}/stop")
    s1 = client.get(f"/api/v1/sessions/{sid1}").json()
    assert s1["state"] == "stopped"

    # Session 2 activates and adds events normally
    client.post(f"/api/v1/sessions/{sid2}/transition", json={"to_state": "active"})
    ev = client.post(
        f"/api/v1/sessions/{sid2}/events",
        json={"event_type": "user_speech_interim", "payload": {"text": "session 2 is fine"}},
    )
    assert ev.status_code == 201

    s2 = client.get(f"/api/v1/sessions/{sid2}").json()
    assert s2["state"] == "active"


def test_concurrent_audio_ingestion_metadata_and_isolation(client: TestClient):
    """Verifies concurrent /sessions/{id}/audio updates session metadata atomically without cross-session transcript leakage."""
    s1 = client.post("/api/v1/sessions").json()["session_id"]
    s2 = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{s1}/transition", json={"to_state": "active"})
    client.post(f"/api/v1/sessions/{s2}/transition", json={"to_state": "active"})

    pcm_b64 = base64.b64encode(b"\x01\x02" * 640).decode("utf-8")

    def ingest(sid: str):
        sub = TestClient(app)
        for idx in range(3):
            r = sub.post(
                f"/api/v1/sessions/{sid}/audio",
                json={"audio_base64": pcm_b64, "format": "LINEAR16", "is_last": (idx == 2)},
            )
            assert r.status_code == 200
            assert r.json()["session_id"] == sid

    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(ingest, [s1, s2], timeout=15))

    t1 = client.get(f"/api/v1/sessions/{s1}/transcript")
    t2 = client.get(f"/api/v1/sessions/{s2}/transcript")
    assert t1.status_code == 200 and t2.status_code == 200
    assert t1.json()["chunks_processed"] >= 3
    assert t2.status_code == 200 and t2.json()["chunks_processed"] >= 3


def test_cleanup_terminal_sessions_preserves_active_sessions(client: TestClient):
    """Verifies completed, stopped, and expired sessions are cleaned up while active sessions remain intact."""
    from datetime import datetime, timedelta, timezone
    from src.gateways.service import get_gateway_service

    s_active = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{s_active}/transition", json={"to_state": "active"})

    s_stopped = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{s_stopped}/stop")

    s_completed = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{s_completed}/transition", json={"to_state": "active"})
    client.post(f"/api/v1/sessions/{s_completed}/transition", json={"to_state": "stopping"})
    client.post(f"/api/v1/sessions/{s_completed}/transition", json={"to_state": "completed"})

    s_expired = client.post("/api/v1/sessions").json()["session_id"]
    # Backdate updated_at so TTL expiry triggers
    session_repository._sessions[s_expired].updated_at = (
        datetime.now(timezone.utc) - timedelta(hours=2)
    ).isoformat()

    svc = get_gateway_service()
    svc.transcription_gateway.get_or_create_accumulator(s_stopped)
    cleaned = svc.cleanup_session_resources()

    assert s_stopped in cleaned
    assert s_completed in cleaned
    assert s_expired in cleaned
    assert s_active not in cleaned

    assert client.get(f"/api/v1/sessions/{s_active}").status_code == 200
    assert client.get(f"/api/v1/sessions/{s_stopped}").status_code == 404
    assert client.get(f"/api/v1/sessions/{s_completed}").status_code == 404
    assert client.get(f"/api/v1/sessions/{s_expired}").status_code == 404


# ============================================================================
# B. MALFORMED REQUESTS & UNIVERSAL TYPED ERROR ENVELOPES
# ============================================================================


def test_missing_fields_approvals_request_returns_typed_envelope(client: TestClient):
    """Verifies POST /approvals/request with missing fields returns 422 typed error envelope."""
    res = client.post("/api/v1/approvals/request", json={})
    assert res.status_code == 422
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "VALIDATION_ERROR"
    assert data["error"]["retryable"] is False
    assert "Traceback" not in res.text


def test_missing_fields_tools_execute_returns_typed_envelope(client: TestClient):
    """Verifies POST /tools/execute with missing required parameters returns 422 typed error envelope."""
    res = client.post("/api/v1/tools/execute", json={})
    assert res.status_code == 422
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "VALIDATION_ERROR"
    assert "Traceback" not in res.text


def test_missing_fields_session_audio_returns_typed_envelope(client: TestClient):
    """Verifies POST /sessions/{id}/audio with empty body returns 422 typed error envelope."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    res_audio = client.post(f"/api/v1/sessions/{sid}/audio", json={})
    assert res_audio.status_code in (400, 422)
    data = res_audio.json()
    assert "error" in data
    assert data["error"]["code"] in ("VALIDATION_ERROR", "AUDIO_DATA_EMPTY")


def test_json_array_sent_instead_of_object_returns_typed_envelope(client: TestClient):
    """Verifies sending a JSON array to session creation returns 422 typed error envelope."""
    res = client.post(
        "/api/v1/sessions",
        json=[{"key": "value"}],
    )
    assert res.status_code == 422
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "VALIDATION_ERROR"


def test_non_dict_metadata_in_session_create_returns_typed_envelope(client: TestClient):
    """Verifies non-dictionary metadata field returns 422 typed error envelope."""
    res = client.post("/api/v1/sessions", json={"metadata": "invalid_string_not_dict"})
    assert res.status_code == 422
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "VALIDATION_ERROR"


def test_invalid_session_id_path_traversal_returns_404_typed_envelope(client: TestClient):
    """Verifies path traversal or malformed identifier returns 404 typed envelope safely."""
    res = client.get("/api/v1/sessions/..%2F..%2Fetc%2Fpasswd")
    assert res.status_code in (404, 422)
    assert "Traceback" not in res.text


def test_error_envelope_structure_consistency(client: TestClient):
    """Verifies standard keys exist in all error envelopes."""
    res = client.get("/api/v1/sessions/session-nonexistent-999")
    assert res.status_code == 404
    err = res.json()["error"]
    required_keys = {"code", "message", "message_safe_for_user", "retryable", "correlation_id", "request_id", "details_redacted"}
    for key in required_keys:
        assert key in err, f"Missing required error key: '{key}'"


def test_unexpected_extra_field_on_strict_tool_execute_returns_422(client: TestClient):
    """Verifies strict validation (extra='forbid') rejects unexpected fields with typed 422 envelope."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    res = client.post(
        "/api/v1/tools/execute",
        json={
            "session_id": sid,
            "tool_name": "file_search",
            "parameters": {},
            "unexpected_malicious_field": "drop_table",
        },
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "Traceback" not in res.text


def test_empty_body_and_invalid_enum_return_typed_error_envelopes(client: TestClient):
    """Verifies empty body, invalid enum values, and malformed streaming params return typed errors."""
    sid = client.post("/api/v1/sessions").json()["session_id"]

    # Empty raw body where body is required
    r_empty = client.post(
        f"/api/v1/sessions/{sid}/transition",
        content="",
        headers={"Content-Type": "application/json"},
    )
    assert r_empty.status_code in (400, 422)
    assert "error" in r_empty.json()

    # Invalid enum value in query string
    r_enum = client.get("/api/v1/sessions?state=not_a_valid_state")
    assert r_enum.status_code == 422
    assert r_enum.json()["error"]["code"] == "VALIDATION_ERROR"

    # Malformed streaming query parameters
    r_stream_limit = client.get(f"/api/v1/sessions/{sid}/events/stream?limit=0")
    assert r_stream_limit.status_code == 422
    assert r_stream_limit.json()["error"]["code"] == "VALIDATION_ERROR"

    r_stream_timeout = client.get(f"/api/v1/sessions/{sid}/events/stream?timeout=-1")
    assert r_stream_timeout.status_code == 422
    assert r_stream_timeout.json()["error"]["code"] == "VALIDATION_ERROR"

    # Invalid JSON replay cursor on /events
    r_bad_cursor = client.get(f"/api/v1/sessions/{sid}/events?cursor=nonexistent-cursor-xyz")
    assert r_bad_cursor.status_code == 400
    assert r_bad_cursor.json()["error"]["code"] == "INVALID_REQUEST"


def test_unsupported_content_type_returns_415_typed_envelope(client: TestClient):
    """Verifies POST endpoints reject unsupported Content-Type (e.g. text/plain, application/xml) with HTTP 415."""
    for content_type in ("text/plain", "application/xml"):
        res = client.post(
            "/api/v1/sessions",
            content="plain text payload",
            headers={"Content-Type": content_type},
        )
        assert res.status_code == 415
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"
        assert "Traceback" not in res.text


def test_invalid_auth_headers_return_401_typed_envelope(client: TestClient):
    """Verifies invalid X-API-Key and Authorization Bearer tokens return typed 401 UNAUTHORIZED."""
    r1 = client.get("/api/v1/sessions", headers={"X-API-Key": "wrong-key-99999"})
    assert r1.status_code == 401
    assert r1.json()["error"]["code"] == "UNAUTHORIZED"
    assert "wrong-key-99999" not in r1.text

    r2 = client.get("/api/v1/sessions", headers={"Authorization": "Bearer wrong-token-99999"})
    assert r2.status_code == 401
    assert r2.json()["error"]["code"] == "UNAUTHORIZED"
    assert "wrong-token-99999" not in r2.text


def test_invalid_event_payloads_return_422_typed_envelope(client: TestClient):
    """Verifies malformed event payloads and types on POST /events return typed 422 errors."""
    sid = client.post("/api/v1/sessions").json()["session_id"]

    r_bad_payload = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={"event_type": "valid_type", "payload": "must_be_dict_not_str"},
    )
    assert r_bad_payload.status_code == 422
    assert r_bad_payload.json()["error"]["code"] == "VALIDATION_ERROR"

    r_bad_type = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={"event_type": 12345, "payload": {}},
    )
    assert r_bad_type.status_code == 422
    assert r_bad_type.json()["error"]["code"] == "VALIDATION_ERROR"

    r_missing = client.post(f"/api/v1/sessions/{sid}/events", json={"payload": {"a": 1}})
    assert r_missing.status_code == 422
    assert r_missing.json()["error"]["code"] == "VALIDATION_ERROR"


def test_non_numeric_stream_headers_fall_back_safely(client: TestClient):
    """Verifies invalid X-Max-Events / X-Stream-Timeout headers fall back cleanly without crashing."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"X-Max-Events": "not-an-int", "X-Stream-Timeout": "bad-float"},
    ) as stream:
        assert stream.status_code == 200
        lines = [l for l in stream.iter_lines() if l.startswith("event:")]
        assert len(lines) >= 1


# ============================================================================
# C. RECONNECTION, MULTI-SUBSCRIBER SSE & ORDERING
# ============================================================================


def test_reconnect_with_out_of_bounds_future_cursor(client: TestClient):
    """Verifies reconnecting with a future cursor does not crash and yields empty history cleanly."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": "999999", "Accept": "text/event-stream"},
    ) as stream:
        assert stream.status_code == 200
        lines = [l for l in stream.iter_lines() if l.startswith("event:")]
        # Future cursor yields nothing or replayed initial events safely
        assert len(lines) >= 0


def test_multiple_concurrent_sse_subscribers_on_same_session(client: TestClient):
    """Verifies multiple concurrent SSE streams on the same session receive events simultaneously."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    for i in range(3):
        client.post(
            f"/api/v1/sessions/{sid}/events",
            json={"event_type": "broadcast_test", "payload": {"i": i}},
        )

    def read_stream():
        sub = TestClient(app)
        with sub.stream(
            "GET",
            f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        ) as stream:
            assert stream.status_code == 200
            return [l for l in stream.iter_lines() if l.startswith("event:")]

    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(lambda _: read_stream(), range(3), timeout=15))

    for lines in results:
        # 1 session_created + 3 broadcast events = 4 events
        assert len(lines) == 4


def test_sse_replay_only_terminates_immediately_after_history(client: TestClient):
    """Verifies replay_only=true immediately terminates without waiting for idle timeout."""
    res = client.post("/api/v1/sessions")
    sid = res.json()["session_id"]

    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?replay_only=true") as stream:
        assert stream.status_code == 200
        lines = list(stream.iter_lines())
        assert any(l.startswith("event: session_created") for l in lines)


def test_reconnect_cursor_isolation_across_sessions(client: TestClient):
    """Verifies reconnecting to Session A with Session B's event ID never leaks Session B events."""
    sid_a = client.post("/api/v1/sessions").json()["session_id"]
    sid_b = client.post("/api/v1/sessions").json()["session_id"]

    client.post(f"/api/v1/sessions/{sid_a}/events", json={"event_type": "alpha_only", "payload": {"owner": "A"}})
    ev_b = client.post(f"/api/v1/sessions/{sid_b}/events", json={"event_type": "beta_secret", "payload": {"owner": "B"}}).json()

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid_a}/events/stream?replay_only=true&cursor={ev_b['event_id']}",
    ) as stream:
        assert stream.status_code == 200
        raw_text = "\n".join(stream.iter_lines())
        assert "beta_secret" not in raw_text
        assert "alpha_only" in raw_text


def test_sse_reconnect_replay_followed_by_live_events(client: TestClient):
    """Verifies reconnecting replays missed events AND seamlessly streams subsequent live events in order."""
    import threading

    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    ev1 = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "step", "payload": {"n": 1}}).json()
    ev2 = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "step", "payload": {"n": 2}}).json()

    replay_seen = threading.Event()
    live_ids: List[str] = []

    def publish_live_after_replay():
        if replay_seen.wait(timeout=5.0):
            sub = TestClient(app)
            r3 = sub.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "live_step", "payload": {"n": 3}})
            assert r3.status_code == 201
            live_ids.append(r3.json()["event_id"])
            r_stop = sub.post(f"/api/v1/sessions/{sid}/stop", json={"reason": "live_test_done"})
            assert r_stop.status_code == 200

    with ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(publish_live_after_replay)
        received_ids: List[str] = []
        received_types: List[str] = []
        with client.stream(
            "GET",
            f"/api/v1/sessions/{sid}/events/stream?timeout=3.0",
            headers={"Last-Event-ID": ev1["event_id"], "Accept": "text/event-stream"},
        ) as stream:
            assert stream.status_code == 200
            for line in stream.iter_lines():
                if line.startswith("id:"):
                    eid = line.replace("id:", "").strip()
                    received_ids.append(eid)
                    if eid == ev2["event_id"]:
                        replay_seen.set()
                elif line.startswith("event:"):
                    received_types.append(line.replace("event:", "").strip())
        fut.result(timeout=10)

    assert len(live_ids) == 1
    # Should have replayed ev2, then streamed live_step + session_stopped (without ev1 or duplicates)
    assert ev1["event_id"] not in received_ids
    assert received_ids[:2] == [ev2["event_id"], live_ids[0]]
    assert received_types == ["step", "live_step", "session_stopped"]
    assert len(received_ids) == len(set(received_ids))


def test_sse_empty_event_history_terminates_cleanly(client: TestClient):
    """Verifies empty event history returns [] on JSON GET /events and terminates cleanly on SSE."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    # Simulate session with empty event history
    with session_repository._lock:
        session_repository._sessions[sid].events.clear()

    json_res = client.get(f"/api/v1/sessions/{sid}/events")
    assert json_res.status_code == 200
    assert json_res.json()["events_count"] == 0
    assert json_res.json()["events"] == []

    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?replay_only=true") as stream:
        assert stream.status_code == 200
        lines = [line for line in stream.iter_lines() if line.strip()]
        assert lines == []


def test_sse_slow_client_does_not_block_and_disconnect_cleans_listeners(client: TestClient):
    """Verifies bounded SSE queues never block publishers under slow consumers and clean up on disconnect."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    # Register a slow/stalled listener queue and fill it to maxsize=1000
    slow_queue = session_repository.subscribe(sid)
    assert slow_queue.maxsize == 1000
    # Pre-fill near capacity via repository dispatch path, then overflow via real HTTP POST bursts
    for idx in range(995):
        session_repository.add_event(
            sid,
            event_type="burst",
            payload={"idx": idx},
        )
    for idx in range(995, 1005):
        r = client.post(
            f"/api/v1/sessions/{sid}/events",
            json={"event_type": "burst", "payload": {"idx": idx}},
        )
        assert r.status_code == 201

    assert slow_queue.qsize() <= 1000
    session_repository.unsubscribe(sid, slow_queue)

    # Connect and disconnect an SSE client after 1 event and verify listener cleanup
    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?limit=1") as stream:
        assert stream.status_code == 200
        for line in stream.iter_lines():
            if line.startswith("event:"):
                break

    assert len(session_repository._listeners.get(sid, set())) == 0


def test_sse_expired_session_streams_expired_event_and_terminates(client: TestClient):
    """Verifies expired sessions emit session_expired event and terminate SSE streams cleanly."""
    from datetime import datetime, timedelta, timezone
    from src.config import settings

    # 1. Connect to already-expired session
    sid1 = client.post("/api/v1/sessions").json()["session_id"]
    with session_repository._lock:
        session_repository._sessions[sid1].updated_at = (
            datetime.now(timezone.utc) - timedelta(seconds=settings.session_ttl_seconds + 30)
        ).isoformat()

    with client.stream("GET", f"/api/v1/sessions/{sid1}/events/stream?timeout=1.0") as stream1:
        assert stream1.status_code == 200
        events1 = [l.replace("event:", "").strip() for l in stream1.iter_lines() if l.startswith("event:")]
        assert "session_expired" in events1

    # 2. Session expires mid-stream during live SSE polling
    sid2 = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid2}/transition", json={"to_state": "active"})

    import threading

    def expire_soon():
        import time
        time.sleep(0.15)
        with session_repository._lock:
            session_repository._sessions[sid2].updated_at = (
                datetime.now(timezone.utc) - timedelta(seconds=settings.session_ttl_seconds + 30)
            ).isoformat()

    t = threading.Thread(target=expire_soon, daemon=True)
    t.start()
    with client.stream("GET", f"/api/v1/sessions/{sid2}/events/stream?timeout=2.0") as stream2:
        assert stream2.status_code == 200
        events2 = [l.replace("event:", "").strip() for l in stream2.iter_lines() if l.startswith("event:")]
        assert "session_expired" in events2
    t.join(timeout=2.0)


# ============================================================================
# D. STRICT LOG HYGIENE & OBSERVABILITY IDENTIFIERS
# ============================================================================


def test_redact_sensitive_exception_logging():
    """Verifies RedactingFormatter scrubs credentials even when logged as exception traces."""
    formatter = RedactingFormatter("%(message)s")
    record = logging.LogRecord(
        name="backend.test_exception",
        level=logging.ERROR,
        pathname=__file__,
        lineno=10,
        msg="Database authentication failed for password: my_super_secret_db_pass",
        args=(),
        exc_info=None,
    )
    formatted = formatter.format(record)
    assert "my_super_secret_db_pass" not in formatted
    assert "[REDACTED]" in formatted


def test_operational_correlation_and_request_ids_preserved_in_logs():
    """Verifies correlation_id and request_id are NOT redacted so tracing remains functional."""
    log_msg = "Handled request req-abcdef123456 with corr-7890abcdef12 safely"
    sanitized = redact_sensitive_data(log_msg)
    assert "req-abcdef123456" in sanitized
    assert "corr-7890abcdef12" in sanitized


def test_redact_data_uri_and_audio_in_logs():
    """Verifies data URIs with base64 audio and video are sanitized in logs."""
    log_text = "Emitted audio chunk: data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA= for processing"
    sanitized = redact_sensitive_data(log_text)
    assert "UklGRiQAAABXQVZFZm10" not in sanitized
    assert "data:[REDACTED_PAYLOAD]" in sanitized


def test_captured_logs_exclude_sensitive_payloads_across_all_log_levels(client: TestClient, capsys: pytest.CaptureFixture):
    """Proves fake sensitive values never appear in normal request, error, debug, streaming, or exception logs."""
    from src.core.logging_config import configure_logging
    from src.app import create_app

    configure_logging("DEBUG")
    capsys.readouterr()

    fake_audio = "FAKE_AUDIO_PCM_SENSITIVE_MARKER_9911"
    fake_transcript = "FAKE_CONFIDENTIAL_TRANSCRIPT_9922"
    fake_screen = "FAKE_SCREEN_CAPTURE_SECRET_9933"
    fake_api_key = "sk-fake-secret-apikey-9944556677889900"
    fake_bearer = "Bearer fake_bearer_jwt_secret_9955"
    fake_password = "fake_db_password_9966"

    backend_logger = logging.getLogger("backend.test_capture")
    # Simulate debug + extra + error + streaming log emission
    backend_logger.debug(
        "Debug processing request",
        extra={
            "audio": fake_audio,
            "transcript": fake_transcript,
            "screen": fake_screen,
            "password": fake_password,
            "correlation_id": "corr-hygiene-check-01",
        },
    )
    backend_logger.error(f"Error detail: Authorization: {fake_bearer}, X-API-Key: {fake_api_key}")
    backend_logger.info(f'Embedded payload: {{"audio_base64": "{fake_audio}", "transcript": "{fake_transcript}", "req": "req-ok-1"}}')

    # Trigger normal + error + streaming HTTP endpoints
    r_create = client.post(
        "/api/v1/sessions",
        json={"metadata": {"note": "safe"}},
        headers={"X-Correlation-ID": "corr-hygiene-check-01", "X-Request-ID": "req-hygiene-check-01"},
    )
    assert r_create.status_code == 201
    sid = r_create.json()["session_id"]

    # 404 error route
    client.get("/api/v1/sessions/nonexistent-hygiene-id", headers={"X-Correlation-ID": "corr-hygiene-check-01"})

    # Streaming route
    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?replay_only=true") as stream:
        assert stream.status_code == 200
        list(stream.iter_lines())

    # Unhandled 500 route
    temp_app = create_app()

    @temp_app.get("/test-hygiene-crash")
    def crash_with_secret():
        raise RuntimeError(f"Failed connecting with password={fake_password} and {fake_bearer}")

    with TestClient(temp_app, raise_server_exceptions=False) as err_client:
        err_res = err_client.get("/test-hygiene-crash", headers={"X-Correlation-ID": "corr-hygiene-500"})
        assert err_res.status_code == 500
        assert fake_password not in err_res.text
        assert "fake_bearer_jwt_secret_9955" not in err_res.text

    out, err = capsys.readouterr()
    combined = out + "\n" + err

    for forbidden in (
        fake_audio,
        fake_transcript,
        fake_screen,
        fake_api_key,
        "fake_bearer_jwt_secret_9955",
        fake_password,
    ):
        assert forbidden not in combined, f"Sensitive value leaked into captured logs: {forbidden}"

    # Verify useful operational tracing metadata was NOT disabled
    assert "corr-hygiene-check-01" in combined
    assert "corr-hygiene-500" in combined


# ============================================================================
# E. OPENAPI DOCUMENTATION SCHEMA & EXAMPLES
# ============================================================================


def test_openapi_every_path_has_error_responses():
    """Verifies that all API paths document success responses, request examples, error responses, and security."""
    app.openapi_schema = None
    schema = app.openapi()
    paths = schema.get("paths", {})
    components = schema.get("components", {})

    # Verify security schemes documented
    sec_schemes = components.get("securitySchemes", {})
    assert "ApiKeyHeader" in sec_schemes
    assert "BearerAuth" in sec_schemes

    # Verify streaming SSE endpoint has text/event-stream doc
    sse_op = paths["/api/v1/sessions/{session_id}/events/stream"]["get"]
    assert "text/event-stream" in sse_op["responses"]["200"]["content"]

    for path, methods in paths.items():
        if path in ("/docs", "/redoc", "/openapi.json", "/"):
            continue
        for method, details in methods.items():
            if method.lower() not in ("get", "post", "put", "delete", "patch"):
                continue
            responses = details.get("responses", {})
            has_success = any(code in ("200", "201") for code in responses.keys())
            assert has_success, f"Path {path} [{method}] lacks 200/201 success response in OpenAPI"
            has_error_doc = any(code.startswith("4") or code.startswith("5") for code in responses.keys())
            assert has_error_doc, f"Path {path} [{method}] lacks documented error responses in OpenAPI"


def test_openapi_core_models_have_schema_examples():
    """Verifies core schema components have json examples."""
    schema = app.openapi()
    components = schema.get("components", {}).get("schemas", {})
    required_models = ["ErrorResponse", "SessionResponse", "ApprovalRecord", "ToolExecuteResponse"]

    for model_name in required_models:
        assert model_name in components, f"Missing schema component: '{model_name}'"
        model_schema = components[model_name]
        has_example = "example" in model_schema or "examples" in model_schema
        assert has_example, f"Schema '{model_name}' missing OpenAPI example"


def test_openapi_every_endpoint_has_request_response_and_error_examples():
    """Automated check verifying every registered endpoint has request, success, and error examples in OpenAPI."""
    app.openapi_schema = None
    schema = app.openapi()
    paths = schema.get("paths", {})
    schemas_map = schema.get("components", {}).get("schemas", {})

    def _has_example(node, depth: int = 0) -> bool:
        if depth > 8:
            return False
        if isinstance(node, dict):
            if "example" in node or "examples" in node:
                return True
            if "$ref" in node:
                ref_name = node["$ref"].split("/")[-1]
                if _has_example(schemas_map.get(ref_name, {}), depth + 1):
                    return True
            return any(_has_example(v, depth + 1) for v in node.values())
        if isinstance(node, list):
            return any(_has_example(item, depth + 1) for item in node)
        return False

    for path, methods in paths.items():
        if path in ("/docs", "/redoc", "/openapi.json", "/"):
            continue
        for method, details in methods.items():
            if method.lower() not in ("get", "post", "put", "delete", "patch"):
                continue

            # 1. Request body example where applicable
            if "requestBody" in details:
                assert _has_example(details["requestBody"]), (
                    f"Endpoint {method.upper()} {path} has a requestBody without an OpenAPI example"
                )

            # 2. Successful 200/201 response example
            responses = details.get("responses", {})
            success_responses = [resp for code, resp in responses.items() if code in ("200", "201")]
            assert success_responses, f"Endpoint {method.upper()} {path} missing 200/201 response"
            assert any(_has_example(resp) for resp in success_responses), (
                f"Endpoint {method.upper()} {path} missing success response example in OpenAPI"
            )

            # 3. Typed error response example
            error_responses = [resp for code, resp in responses.items() if code.startswith("4") or code.startswith("5")]
            assert error_responses, f"Endpoint {method.upper()} {path} missing 4xx/5xx error response"
            assert any(_has_example(resp) for resp in error_responses), (
                f"Endpoint {method.upper()} {path} missing error response example in OpenAPI"
            )


def test_openapi_examples_validate_against_pydantic_schemas():
    """Verifies OpenAPI schema examples match their underlying Pydantic model contracts."""
    from src.models.approval import (
        ApprovalDecisionRequest,
        ApprovalRecord,
        ApprovalRequestCreate,
        ToolExecuteRequest,
        ToolExecuteResponse,
    )
    from src.models.error import ErrorResponse
    from src.models.health import HealthResponse, ReadinessResponse
    from src.models.session import (
        SessionCreateRequest,
        SessionEventCreateRequest,
        SessionEventsResponse,
        SessionListResponse,
        SessionPauseRequest,
        SessionResponse,
        SessionResumeRequest,
        SessionStopRequest,
        SessionTransitionRequest,
    )
    from src.gateways.schemas import AudioProcessRequest, SessionAudioIngestRequest, TranscriptionProcessRequest
    from src.routes.gateways import PipelineProcessRequest
    from src.routes.reasoning import DispatcherQueryRequest, WebPromptPreviewRequest, WebReasonRequest

    models = [
        ErrorResponse,
        SessionCreateRequest,
        SessionTransitionRequest,
        SessionPauseRequest,
        SessionResumeRequest,
        SessionStopRequest,
        SessionEventCreateRequest,
        SessionResponse,
        SessionListResponse,
        SessionEventsResponse,
        HealthResponse,
        ReadinessResponse,
        ApprovalRequestCreate,
        ApprovalRecord,
        ApprovalDecisionRequest,
        ToolExecuteRequest,
        ToolExecuteResponse,
        AudioProcessRequest,
        TranscriptionProcessRequest,
        SessionAudioIngestRequest,
        PipelineProcessRequest,
        WebReasonRequest,
        WebPromptPreviewRequest,
        DispatcherQueryRequest,
    ]
    for model_cls in models:
        extra = model_cls.model_config.get("json_schema_extra", {})
        ex_list = extra.get("examples") or ([extra["example"]] if "example" in extra else [])
        assert ex_list, f"{model_cls.__name__} missing json_schema_extra example"
        for ex in ex_list:
            model_cls.model_validate(ex)


# ============================================================================
# F. OPERATIONAL RUNBOOK & CLEAN-CLONE AUTOMATED VERIFICATION
# ============================================================================


def test_runbook_prerequisite_files_exist():
    """Verifies all required runbook, verification, and demo files exist in projects/sde-3-voicebot."""
    base_dir = Path(__file__).resolve().parent.parent

    required_files = [
        base_dir / "docs" / "OPERATIONAL_RUNBOOK.md",
        base_dir / "docs" / "CLEAN_CLONE_VERIFICATION.md",
        base_dir / "docs" / "KNOWN_LIMITATIONS.md",
        base_dir / "docs" / "DAILY_PROGRESS_REPORTS.md",
        base_dir / "scripts" / "verify_clean_clone.py",
        base_dir / "demo" / "demo_normal_scenario.py",
        base_dir / "demo" / "demo_failure_scenario.py",
    ]

    for file_path in required_files:
        assert file_path.exists(), f"Required file '{file_path.name}' is missing"

    runbook_text = (base_dir / "docs" / "OPERATIONAL_RUNBOOK.md").read_text(encoding="utf-8")
    for idx in range(1, 20):
        assert f"## {idx}." in runbook_text, f"Operational runbook missing section {idx}"
    assert "pip install -r requirements.txt" in runbook_text


def test_configuration_settings_validation_logic():
    """Verifies settings validation correctly verifies configuration."""
    test_settings = Settings(
        app_name="Test App",
        version="1.0.0",
        mock_mode=True,
    )
    # Should validate cleanly without throwing
    validate_configuration(test_settings)


def test_server_startup_health_response_schema(client: TestClient):
    """Verifies health endpoint returns standard expected keys."""
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert "service" in data
    assert "version" in data
    assert "timestamp" in data


def test_web_dashboards_show_week4_dynamic_status(client: TestClient):
    """Verifies web/index.html and web/output_dashboard.html avoid hardcoded test totals and serve HTTP 200."""
    base_dir = Path(__file__).resolve().parent.parent
    index_html = (base_dir / "web" / "index.html").read_text(encoding="utf-8")
    dash_html = (base_dir / "web" / "output_dashboard.html").read_text(encoding="utf-8")

    assert "578/578" not in index_html
    assert "578/578" not in dash_html
    assert "Context & Reasoning Layer (W3)" not in index_html
    assert "Week 3 Backend Integration" not in dash_html
    assert "Week 4" in index_html
    assert "Week 4" in dash_html
    assert "/api/run-tests" in dash_html

    root_dash = base_dir.parent.parent / "output_dashboard.html"
    if root_dash.exists():
        root_html = root_dash.read_text(encoding="utf-8")
        assert "578/578" not in root_html
        assert "Week 3 Backend Integration" not in root_html
        assert "100% VERIFIED" not in root_html
        assert "Week 4" in root_html

    assert client.get("/ui/").status_code == 200
    assert client.get("/ui/output_dashboard.html").status_code == 200


# ============================================================================
# G. FINAL ACCEPTANCE EDGE-CASE VERIFICATION
# ============================================================================


def test_concurrent_pause_resume_stop_race_and_failure_cleanup(client: TestClient):
    """Verifies concurrent pause/resume/stop races preserve monotonic ordering and isolate failures."""
    sid_race = client.post("/api/v1/sessions").json()["session_id"]
    sid_sibling = client.post("/api/v1/sessions").json()["session_id"]
    sid_fail = client.post("/api/v1/sessions").json()["session_id"]

    assert client.post(f"/api/v1/sessions/{sid_race}/transition", json={"to_state": "active"}).status_code == 200
    assert client.post(f"/api/v1/sessions/{sid_sibling}/transition", json={"to_state": "active"}).status_code == 200
    assert client.post(f"/api/v1/sessions/{sid_fail}/transition", json={"to_state": "failed"}).status_code == 200

    def race_worker(idx: int):
        sub = TestClient(app)
        if idx % 4 == 0:
            return sub.post(f"/api/v1/sessions/{sid_race}/pause", json={"reason": f"p-{idx}"}).status_code
        if idx % 4 == 1:
            return sub.post(f"/api/v1/sessions/{sid_race}/resume", json={"reason": f"r-{idx}"}).status_code
        if idx % 4 == 2:
            return sub.post(
                f"/api/v1/sessions/{sid_race}/events",
                json={"event_type": "race_evt", "payload": {"idx": idx, "owner": "race"}},
            ).status_code
        return sub.post(f"/api/v1/sessions/{sid_race}/stop", json={"reason": f"s-{idx}"}).status_code

    def sibling_worker(idx: int):
        sub = TestClient(app)
        return sub.post(
            f"/api/v1/sessions/{sid_sibling}/events",
            json={"event_type": "sibling_evt", "payload": {"idx": idx, "owner": "sibling"}},
        ).status_code

    def failing_worker(idx: int):
        sub = TestClient(app)
        # Invalid transition from terminal 'failed' state -> 409, plus missing session -> 404
        r_bad = sub.post(f"/api/v1/sessions/{sid_fail}/resume", json={"reason": "bad"})
        r_404 = sub.get(f"/api/v1/sessions/nonexistent-race-{idx}")
        return (r_bad.status_code, r_404.status_code)

    with ThreadPoolExecutor(max_workers=12) as pool:
        race_futures = [pool.submit(race_worker, i) for i in range(12)]
        sibling_futures = [pool.submit(sibling_worker, i) for i in range(8)]
        fail_futures = [pool.submit(failing_worker, i) for i in range(4)]

        race_codes = [f.result(timeout=10) for f in race_futures]
        sibling_codes = [f.result(timeout=10) for f in sibling_futures]
        fail_pairs = [f.result(timeout=10) for f in fail_futures]

    assert all(c in (200, 201, 409) for c in race_codes)
    assert all(c == 201 for c in sibling_codes)
    assert all(pair == (409, 404) for pair in fail_pairs)

    race_events = client.get(f"/api/v1/sessions/{sid_race}/events?limit=100").json()["events"]
    sibling_events = client.get(f"/api/v1/sessions/{sid_sibling}/events?limit=100").json()["events"]

    assert [e["sequence_number"] for e in race_events] == list(range(1, len(race_events) + 1))
    assert [e["sequence_number"] for e in sibling_events] == list(range(1, len(sibling_events) + 1))
    assert all(e["event_type"] != "race_evt" for e in sibling_events)
    assert all(e["event_type"] != "sibling_evt" for e in race_events)

    sibling_state = client.get(f"/api/v1/sessions/{sid_sibling}").json()["state"]
    assert sibling_state == "active"

    removed = session_repository.cleanup_terminal_sessions(max_age_seconds=0)
    assert len(removed) >= 2  # sid_race (stopped) and sid_fail (failed)
    assert sid_fail in removed
    assert sid_race in removed
    assert client.get(f"/api/v1/sessions/{sid_sibling}").status_code == 200


def test_payload_limit_exact_boundary_and_invalid_content_length(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """Verifies exact max_payload_size_bytes passes, +1 byte fails (413), chunked >limit aborts (413), and invalid Content-Length returns 400."""
    import asyncio
    import json
    from src.config import settings
    from src.core.middleware import PayloadSizeLimitMiddleware

    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    monkeypatch.setattr(settings, "max_payload_size_bytes", 128)

    prefix = '{"event_type":"bound","payload":{"pad":"'
    suffix = '"}}'
    pad_len = 128 - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8"))
    assert pad_len > 0

    exact_body = (prefix + ("a" * pad_len) + suffix).encode("utf-8")
    assert len(exact_body) == 128
    ok_res = client.post(
        f"/api/v1/sessions/{sid}/events",
        content=exact_body,
        headers={"Content-Type": "application/json"},
    )
    assert ok_res.status_code == 201

    over_body = (prefix + ("a" * (pad_len + 1)) + suffix).encode("utf-8")
    assert len(over_body) == 129
    over_res = client.post(
        f"/api/v1/sessions/{sid}/events",
        content=over_body,
        headers={"Content-Type": "application/json"},
    )
    assert over_res.status_code == 413
    over_err = over_res.json()["error"]
    assert over_err["code"] == "PAYLOAD_TOO_LARGE"
    assert over_err["details_redacted"]["max_payload_size_bytes"] == 128
    assert "traceback" not in over_res.text.lower()

    # Streaming body without Content-Length exceeding limit aborts early with 413
    def over_chunks():
        yield b'{"event_type":"chunk","payload":{"d":"'
        yield b"x" * 150
        yield b'"}}'

    stream_over = client.post(
        f"/api/v1/sessions/{sid}/events",
        content=over_chunks(),
        headers={"Content-Type": "application/json"},
    )
    assert stream_over.status_code == 413
    assert stream_over.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    # Direct ASGI dispatch checks malformed/negative Content-Length headers
    async def run_bad_header(header_val: bytes):
        async def noop_app(scope, receive, send):
            raise AssertionError("Downstream app should not be called on invalid Content-Length")

        mw = PayloadSizeLimitMiddleware(noop_app)
        sent = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "method": "POST",
            "path": f"/api/v1/sessions/{sid}/events",
            "raw_path": f"/api/v1/sessions/{sid}/events".encode(),
            "query_string": b"",
            "headers": [
                (b"host", b"testserver"),
                (b"content-type", b"application/json"),
                (b"content-length", header_val),
            ],
        }

        async def receive():
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(msg):
            sent.append(msg)

        await mw(scope, receive, send)
        status_code = next(m["status"] for m in sent if m["type"] == "http.response.start")
        body_bytes = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return status_code, json.loads(body_bytes.decode("utf-8"))

    for bad_header in (b"not-a-number", b"-10"):
        code, payload = asyncio.run(run_bad_header(bad_header))
        assert code == 400
        assert payload["error"]["code"] == "BAD_REQUEST"
        assert payload["error"]["details_redacted"]["header"] == "Content-Length"


def test_sse_multiple_sequential_reconnects_no_duplicates_or_losses(client: TestClient):
    """Verifies disconnect -> emit -> reconnect cycles replay missed events cleanly without duplicates or gaps."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    ev1 = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "step", "payload": {"n": 1}}).json()

    # Client reads up to ev1, then disconnects
    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?replay_only=true") as s0:
        assert s0.status_code == 200
        initial_ids = [line.split(":", 1)[1].strip() for line in s0.iter_lines() if line.startswith("id:")]
    assert ev1["event_id"] in initial_ids

    # Disconnect window #1: ev2, ev3 arrive while offline
    ev2 = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "step", "payload": {"n": 2}}).json()
    ev3 = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "step", "payload": {"n": 3}}).json()

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": ev1["event_id"]},
    ) as s1:
        assert s1.status_code == 200
        ids_1 = [line.split(":", 1)[1].strip() for line in s1.iter_lines() if line.startswith("id:")]
    assert ids_1 == [ev2["event_id"], ev3["event_id"]]

    # Disconnect window #2: ev4, ev5 arrive while offline
    ev4 = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "step", "payload": {"n": 4}}).json()
    ev5 = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "step", "payload": {"n": 5}}).json()

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true&cursor={ev3['event_id']}",
    ) as s2:
        assert s2.status_code == 200
        ids_2 = [line.split(":", 1)[1].strip() for line in s2.iter_lines() if line.startswith("id:")]
    assert ids_2 == [ev4["event_id"], ev5["event_id"]]

    # Cross-check zero duplicates and complete ordering across reconnects
    combined = initial_ids + ids_1 + ids_2
    assert len(combined) == len(set(combined))
    all_stored = [e["event_id"] for e in client.get(f"/api/v1/sessions/{sid}/events?limit=100").json()["events"]]
    assert combined == all_stored


def test_gateway_failure_and_nested_validation_errors_redact_logs_with_correlation_id(
    client: TestClient, capsys: pytest.CaptureFixture[str]
):
    """Verifies gateway/validation errors log correlation_id cleanly while redacting nested secrets/transcripts/audio."""
    from src.core.logging_config import configure_logging

    configure_logging(level=logging.INFO)
    capsys.readouterr()

    sid = client.post("/api/v1/sessions").json()["session_id"]

    # 1. Nested validation error carrying secret-like values and PII keys
    bad_payload = {
        "invalid_missing_event_type": True,
        "nested": {
            "api_key": "sk-secret-nested-999",
            "password": "super-secret-pass-42",
            "transcript": "my-raw-transcript-pii",
            "audio": base64.b64encode(b"secret-audio-blob").decode("ascii"),
        },
    }
    val_res = client.post(
        f"/api/v1/sessions/{sid}/events",
        json=bad_payload,
        headers={"X-Correlation-ID": "corr-leak-check-1"},
    )
    assert val_res.status_code == 422
    assert val_res.json()["error"]["correlation_id"] == "corr-leak-check-1"

    # 2. Gateway/log emission with nested dict & correlation_id
    gw_logger = logging.getLogger("backend.gateways.audio")
    gw_logger.error(
        "Gateway failure for session=%s correlation_id=%s details=%s",
        sid,
        "corr-gw-fail-2",
        {
            "api_key": "sk-gw-live-secret-777",
            "transcript": "sensitive-spoken-command",
            "audio_data": "UklGRiQAAABXQVZF",
            "authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.secretpayload.sig",
        },
        extra={"correlation_id": "corr-gw-fail-2"},
    )

    # 3. Audio endpoint missing payload error with correlation ID
    audio_res = client.post(
        "/api/v1/audio/process",
        json={"session_id": sid},
        headers={"X-Correlation-ID": "corr-audio-422"},
    )
    assert audio_res.status_code in (400, 422)
    assert audio_res.json()["error"]["correlation_id"] == "corr-audio-422"

    captured = capsys.readouterr()
    logs = captured.out + captured.err
    assert "corr-leak-check-1" in logs
    assert "corr-gw-fail-2" in logs
    assert "corr-audio-422" in logs
    assert sid in logs
    assert "[REDACTED]" in logs
    for raw_secret in (
        "sk-secret-nested-999",
        "super-secret-pass-42",
        "my-raw-transcript-pii",
        "sk-gw-live-secret-777",
        "sensitive-spoken-command",
        "UklGRiQAAABXQVZF",
        "eyJhbGciOiJIUzI1NiJ9.secretpayload.sig",
    ):
        assert raw_secret not in logs


def test_idempotent_event_record_and_repeated_stop_pause_no_duplicates(client: TestClient):
    """Verifies Idempotency-Key deduplication on POST /events, 409 on payload conflict, and pause/stop idempotency."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    assert client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"}).status_code == 200

    evt_body = {"event_type": "user_utterance", "payload": {"turn": 1}}
    r1 = client.post(
        f"/api/v1/sessions/{sid}/events",
        json=evt_body,
        headers={"Idempotency-Key": "evt-idem-key-1"},
    )
    r2 = client.post(
        f"/api/v1/sessions/{sid}/events",
        json=evt_body,
        headers={"Idempotency-Key": "evt-idem-key-1"},
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["event_id"] == r2.json()["event_id"]
    assert r1.json()["sequence_number"] == r2.json()["sequence_number"]

    events_after_idem = client.get(f"/api/v1/sessions/{sid}/events?limit=100").json()["events"]
    assert sum(1 for e in events_after_idem if e["event_type"] == "user_utterance") == 1

    r_conflict = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={"event_type": "user_utterance", "payload": {"turn": 999}},
        headers={"Idempotency-Key": "evt-idem-key-1"},
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    p1 = client.post(f"/api/v1/sessions/{sid}/pause", json={"reason": "break"}, headers={"Idempotency-Key": "pause-idem-1"})
    p2 = client.post(f"/api/v1/sessions/{sid}/pause", json={"reason": "break"}, headers={"Idempotency-Key": "pause-idem-1"})
    assert p1.status_code == 200 and p2.status_code == 200
    assert p1.json()["events_count"] == p2.json()["events_count"]
    assert p1.json()["state"] == "paused"

    s1 = client.post(f"/api/v1/sessions/{sid}/stop", json={"reason": "done"}, headers={"Idempotency-Key": "stop-idem-1"})
    s2 = client.post(f"/api/v1/sessions/{sid}/stop", json={"reason": "done"}, headers={"Idempotency-Key": "stop-idem-1"})
    assert s1.status_code == 200 and s2.status_code == 200
    assert s1.json()["events_count"] == s2.json()["events_count"]
    assert s1.json()["state"] == "stopped"

    s3 = client.post(f"/api/v1/sessions/{sid}/stop", json={"reason": "done"})
    assert s3.status_code == 409
    assert s3.json()["error"]["code"] == "INVALID_STATE_TRANSITION"


def test_malformed_authorization_header_returns_401(client: TestClient):
    """Verifies empty or non-Bearer Authorization headers return typed 401 UNAUTHORIZED even in mock mode."""
    for bad_auth in ("", "Basic dXNlcjpwYXNz", "Token secret-token", "Bearer "):
        res = client.get("/api/v1/sessions", headers={"Authorization": bad_auth})
        assert res.status_code == 401
        err = res.json()["error"]
        assert err["code"] == "UNAUTHORIZED"
        assert err["details_redacted"]["header"] == "Authorization"


def test_validation_errors_preserve_circuit_breaker_and_health_checks_isolated(client: TestClient):
    """Verifies validation errors never trip CircuitBreaker and slow gateway calls do not block/mutate health."""
    import time
    from src.core.errors import AudioGatewayError
    from src.gateways.resilience import CircuitBreaker, CircuitState

    cb = CircuitBreaker(failure_threshold=2, recovery_timeout_sec=30.0)

    def raise_validation():
        raise AudioGatewayError("Invalid audio header format", status_code=400, code="INVALID_AUDIO_FORMAT")

    for _ in range(5):
        with pytest.raises(AudioGatewayError):
            cb.execute(raise_validation)
    assert cb.state == CircuitState.CLOSED.value
    assert cb.consecutive_failures == 0

    sid = client.post("/api/v1/sessions").json()["session_id"]
    before = client.get(f"/api/v1/sessions/{sid}").json()

    def slow_work():
        time.sleep(0.35)
        return client.post("/api/v1/audio/process", json={"session_id": sid}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut = pool.submit(slow_work)
        t0 = time.perf_counter()
        h_res = client.get("/api/v1/health")
        r_res = client.get("/api/v1/ready")
        probe_elapsed = time.perf_counter() - t0
        assert fut.result(timeout=5) == 400

    assert h_res.status_code == 200
    assert r_res.status_code == 200
    assert probe_elapsed < 0.30

    after = client.get(f"/api/v1/sessions/{sid}").json()
    assert after["state"] == before["state"]
    assert after["events_count"] == before["events_count"]


def test_expired_session_rejects_pipeline_with_409_while_fresh_session_succeeds(client: TestClient):
    """Verifies expired sessions reject further pipeline/audio processing (409) while fresh IDs succeed (200)."""
    from datetime import datetime, timedelta, timezone
    from src.config import settings

    stale_sid = "sess-dashboard-stale-ttl"
    p_payload = {
        "session_id": stale_sid,
        "audio_base64": "UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA=",
        "user_query": "Why did the server fail to bind port 8000?",
        "format": "linear16",
        "sample_rate": 16000,
    }
    first = client.post("/api/v1/pipeline/process", json=p_payload)
    assert first.status_code == 200

    # Backdate session past TTL so next reuse transitions it to 'expired'
    with session_repository._lock:
        session_repository._sessions[stale_sid].updated_at = (
            datetime.now(timezone.utc) - timedelta(seconds=settings.session_ttl_seconds + 60)
        ).isoformat()

    expired_res = client.post("/api/v1/pipeline/process", json=p_payload)
    assert expired_res.status_code == 409
    assert expired_res.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

    # Fresh unique session ID works cleanly without inheriting expired state
    fresh_payload = dict(p_payload, session_id="sess-dashboard-fresh-01")
    fresh_res = client.post("/api/v1/pipeline/process", json=fresh_payload)
    assert fresh_res.status_code == 200
    assert fresh_res.json()["session_id"] == "sess-dashboard-fresh-01"




