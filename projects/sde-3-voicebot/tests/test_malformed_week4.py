"""Week 4 Phase 3: Malformed Requests and Universal Typed Error Envelope Verification Tests."""
from typing import Any, Dict

import pytest
from starlette.testclient import TestClient

from src.app import app


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _assert_safe_error_envelope(response, expected_status: int) -> Dict[str, Any]:
    assert response.status_code == expected_status, f"Expected {expected_status}, got {response.status_code}: {response.text}"
    body = response.json()
    assert "error" in body and isinstance(body["error"], dict)
    err = body["error"]
    for key in ("code", "message", "message_safe_for_user", "retryable", "correlation_id", "request_id"):
        assert key in err and err[key] is not None

    lowered = response.text.lower()
    for leak_marker in ("traceback", "file \"", ".py\", line", "site-packages"):
        assert leak_marker not in lowered
    return err


def test_malformed_json_and_empty_bodies_return_safe_4xx(client: TestClient):
    """Verifies invalid JSON syntax and empty/invalid bodies return typed 400/422 envelopes across endpoints."""
    sid = client.post("/api/v1/sessions").json()["session_id"]

    json_endpoints = [
        ("POST", "/api/v1/sessions"),
        ("POST", f"/api/v1/sessions/{sid}/events"),
        ("POST", f"/api/v1/sessions/{sid}/transition"),
        ("POST", "/api/v1/audio/process"),
        ("POST", "/api/v1/approvals/request"),
        ("POST", "/api/reason"),
    ]
    for method, path in json_endpoints:
        res = client.request(
            method,
            path,
            content=b"{broken-json",
            headers={"Content-Type": "application/json"},
        )
        err = _assert_safe_error_envelope(res, 400)
        assert err["code"] == "BAD_REQUEST"

    # Endpoints requiring non-empty bodies reject empty {} with 422 VALIDATION_ERROR
    for path in (f"/api/v1/sessions/{sid}/events", f"/api/v1/sessions/{sid}/transition", "/api/v1/approvals/request", "/api/reason"):
        res_empty = client.post(path, json={})
        err = _assert_safe_error_envelope(res_empty, 422)
        assert err["code"] == "VALIDATION_ERROR"


def test_wrong_field_types_unknown_ids_and_illegal_transitions_leave_state_intact(client: TestClient):
    """Verifies type errors (422), unknown IDs (404), and illegal transitions (409) never mutate valid state."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    baseline = client.get(f"/api/v1/sessions/{sid}").json()
    assert baseline["state"] == "created"
    initial_events = baseline["events_count"]

    # Wrong field types
    r_type = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={"event_type": 12345, "payload": ["invalid", "list"]},
    )
    _assert_safe_error_envelope(r_type, 422)

    # Illegal lifecycle transitions (created -> paused, created -> resume)
    r_pause = client.post(f"/api/v1/sessions/{sid}/pause", json={"reason": "too_early"})
    err_pause = _assert_safe_error_envelope(r_pause, 409)
    assert err_pause["code"] == "INVALID_STATE_TRANSITION"

    # Unknown session IDs
    for path in ("/api/v1/sessions/missing-session-id", "/api/v1/sessions/missing-session-id/events", "/api/v1/sessions/missing-session-id/transcript"):
        err_404 = _assert_safe_error_envelope(client.get(path), 404)
        assert err_404["code"] == "SESSION_NOT_FOUND"

    # Unknown approval ID
    _assert_safe_error_envelope(client.get("/api/v1/approvals/missing-appr-id"), 404)

    # Original valid session state remains completely untouched
    after = client.get(f"/api/v1/sessions/{sid}").json()
    assert after["state"] == "created"
    assert after["events_count"] == initial_events


def test_invalid_headers_content_type_query_params_and_cursors(client: TestClient):
    """Verifies unsupported Content-Type (415), invalid auth headers (401), bad query bounds (422), and bad cursors (400)."""
    sid = client.post("/api/v1/sessions").json()["session_id"]

    # Unsupported Content-Type
    r_ct = client.post(
        f"/api/v1/sessions/{sid}/events",
        content=b"event_type=hello",
        headers={"Content-Type": "text/plain"},
    )
    err_ct = _assert_safe_error_envelope(r_ct, 415)
    assert err_ct["code"] == "UNSUPPORTED_MEDIA_TYPE"

    # Invalid X-API-Key & non-Bearer Authorization
    _assert_safe_error_envelope(client.get("/api/v1/sessions", headers={"X-API-Key": "bad-key"}), 401)
    _assert_safe_error_envelope(client.get("/api/v1/sessions", headers={"Authorization": "Basic abc123"}), 401)

    # Invalid query params on pagination / SSE
    _assert_safe_error_envelope(client.get(f"/api/v1/sessions/{sid}/events?limit=0"), 422)
    _assert_safe_error_envelope(client.get(f"/api/v1/sessions/{sid}/events?offset=-1"), 422)
    _assert_safe_error_envelope(client.get(f"/api/v1/sessions/{sid}/events/stream?limit=0"), 422)
    _assert_safe_error_envelope(client.get(f"/api/v1/sessions/{sid}/events/stream?timeout=-1"), 422)

    # Invalid non-numeric cursor on JSON events endpoint
    err_cur = _assert_safe_error_envelope(
        client.get(f"/api/v1/sessions/{sid}/events?cursor=not-an-event-id"),
        400,
    )
    assert err_cur["code"] == "INVALID_REQUEST"


def test_malformed_streamed_request_over_limit_rejected_safely(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """Verifies chunked/streamed oversized requests abort cleanly with 413 PAYLOAD_TOO_LARGE."""
    from src.config import settings

    sid = client.post("/api/v1/sessions").json()["session_id"]
    monkeypatch.setattr(settings, "max_payload_size_bytes", 64)

    def chunked_oversized():
        yield b'{"event_type":"bad_stream","payload":{"blob":"'
        yield b"z" * 100
        yield b'"}}'

    res = client.post(
        f"/api/v1/sessions/{sid}/events",
        content=chunked_oversized(),
        headers={"Content-Type": "application/json"},
    )
    err = _assert_safe_error_envelope(res, 413)
    assert err["code"] == "PAYLOAD_TOO_LARGE"


def test_method_not_allowed_and_run_tests_security_guards(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """Verifies HTTP 405 envelope formatting and /api/run-tests concurrency lock & production-mode guards."""
    from src.config import settings
    from src.routes import reasoning as reasoning_mod

    for method, path in (("DELETE", "/api/v1/health"), ("PUT", "/api/v1/sessions"), ("DELETE", "/api/reason")):
        res = client.request(method, path)
        err = _assert_safe_error_envelope(res, 405)
        assert err["code"] == "METHOD_NOT_ALLOWED"

    # Concurrent lock prevents parallel /api/run-tests abuse
    acquired = reasoning_mod._test_runner_lock.acquire(blocking=False)
    assert acquired
    try:
        busy_res = client.get("/api/run-tests")
        err_busy = _assert_safe_error_envelope(busy_res, 429)
        assert err_busy["code"] == "TOO_MANY_REQUESTS"
    finally:
        reasoning_mod._test_runner_lock.release()

    # Non-mock production environment disables /api/run-tests
    monkeypatch.setattr(settings, "mock_mode", False)
    monkeypatch.setattr(settings, "environment", "production")
    prod_res = client.get("/api/run-tests", headers={"X-API-Key": "dev-local-key"})
    err_prod = _assert_safe_error_envelope(prod_res, 403)
    assert err_prod["code"] == "FORBIDDEN"


def test_extra_fields_policy_and_unknown_routes(client: TestClient):
    """Verifies extra="forbid" rejects extra fields (422), default schemas accept valid extras, and unknown routes return 404."""
    sid = client.post("/api/v1/sessions", json={"unexpected_optional_extra": "ignored"}).json()["session_id"]

    # ToolExecuteRequest declares extra="forbid" -> rejects unknown field with 422 VALIDATION_ERROR
    r_extra_forbid = client.post(
        "/api/v1/tools/execute",
        json={"session_id": sid, "tool_name": "file_search", "parameters": {}, "unexpected_field": True},
    )
    err_extra = _assert_safe_error_envelope(r_extra_forbid, 422)
    assert err_extra["code"] == "VALIDATION_ERROR"

    # Unknown route returns typed 404 envelope without traceback
    r_404 = client.get("/api/v1/does-not-exist-endpoint")
    err_404 = _assert_safe_error_envelope(r_404, 404)
    assert err_404["code"] == "NOT_FOUND"

    # Malformed prompt_version on pipeline/reason endpoints must fail cleanly with 422, never 500
    r_bad_ver = client.post(
        "/api/v1/pipeline/process",
        json={
            "session_id": sid,
            "user_query": "Why did the server fail?",
            "prompt_version": "v1",
        },
    )
    err_ver = _assert_safe_error_envelope(r_bad_ver, 422)
    assert err_ver["code"] == "VALIDATION_ERROR"




