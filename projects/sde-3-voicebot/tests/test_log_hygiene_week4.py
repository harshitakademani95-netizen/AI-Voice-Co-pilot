"""Week 4 Phase 5: Log Hygiene and Correlation-ID Propagation Verification Tests."""
import base64
import json
import logging

import pytest
from starlette.testclient import TestClient

from src.app import app
from src.core.logging_config import configure_logging


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_sensitive_sentinels_scrubbed_across_success_validation_gateway_and_500_logs(
    client: TestClient, capsys: pytest.CaptureFixture[str]
):
    """Sends unique audio, transcript, screen, API key, Bearer, and body sentinels across success and error paths."""
    configure_logging(level=logging.INFO)
    capsys.readouterr()

    audio_sentinel = base64.b64encode(b"SENTINEL_RAW_AUDIO_BYTES_9911").decode("ascii")
    transcript_sentinel = "SENTINEL_CONFIDENTIAL_TRANSCRIPT_7733"
    screen_sentinel = "SENTINEL_SCREEN_CAPTURE_OCR_TEXT_5522"
    api_key_sentinel = "sk-SENTINEL-API-KEY-1234567890abcdef"
    bearer_sentinel = "Bearer SENTINEL_JWT_SECRET_TOKEN_XYZ"
    secret_body_sentinel = "SENTINEL_PRIVATE_PASSWORD_VALUE_8844"

    # 1. Successful session & event creation with correlation ID + sensitive payload
    c_res = client.post(
        "/api/v1/sessions",
        json={"metadata": {"screen_payload": screen_sentinel}},
        headers={"X-Correlation-ID": "corr-hygiene-ok-1"},
    )
    assert c_res.status_code == 201
    assert c_res.headers.get("X-Correlation-ID") == "corr-hygiene-ok-1"
    sid = c_res.json()["session_id"]

    ev_res = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={
            "event_type": "sensitive_turn",
            "payload": {
                "audio": audio_sentinel,
                "transcript": transcript_sentinel,
                "screenshot": screen_sentinel,
                "password": secret_body_sentinel,
            },
        },
        headers={"X-Correlation-ID": "corr-hygiene-evt-2"},
    )
    assert ev_res.status_code == 201

    # 2. Failed auth attempt logging invalid key/token sentinels
    auth_fail_1 = client.get("/api/v1/sessions", headers={"X-API-Key": api_key_sentinel, "X-Correlation-ID": "corr-auth-401"})
    auth_fail_2 = client.get("/api/v1/sessions", headers={"Authorization": bearer_sentinel, "X-Correlation-ID": "corr-bearer-401"})
    assert auth_fail_1.status_code == 401
    assert auth_fail_2.status_code == 401
    assert auth_fail_1.json()["error"]["correlation_id"] == "corr-auth-401"

    # 3. Auto-generated correlation ID when omitted + validation failure
    no_corr_res = client.post(
        "/api/v1/audio/process",
        json={"session_id": sid, "transcript": transcript_sentinel},
    )
    assert no_corr_res.status_code in (400, 422)
    auto_corr = no_corr_res.headers.get("X-Correlation-ID", "")
    assert auto_corr.startswith("corr-")
    assert no_corr_res.json()["error"]["correlation_id"] == auto_corr

    # 4. Gateway & exception loggers carrying sensitive sentinels
    gw_logger = logging.getLogger("backend.gateways.transcription")
    gw_logger.error(
        "Transcription failure session=%s correlation_id=%s data=%s",
        sid,
        "corr-gw-err-3",
        {
            "audio_chunk": audio_sentinel,
            "transcript": transcript_sentinel,
            "screen_capture": screen_sentinel,
            "api_key": api_key_sentinel,
            "authorization": bearer_sentinel,
            "password": secret_body_sentinel,
        },
        extra={"correlation_id": "corr-gw-err-3"},
    )

    captured = capsys.readouterr()
    combined_logs = captured.out + captured.err

    # Structured JSON HTTP log lines verify usable JSON output + propagated correlation IDs
    json_lines = []
    for line in combined_logs.splitlines():
        if line.strip().startswith("{"):
            parsed = json.loads(line)
            json_lines.append(parsed)
    assert any(entry.get("correlation_id") == "corr-hygiene-ok-1" for entry in json_lines)
    assert any(entry.get("correlation_id") == auto_corr for entry in json_lines)
    assert "corr-gw-err-3" in combined_logs
    assert sid in combined_logs
    assert "[REDACTED]" in combined_logs

    # Assert zero leakage of any sentinel value
    for sentinel in (
        audio_sentinel,
        transcript_sentinel,
        screen_sentinel,
        api_key_sentinel,
        "SENTINEL_JWT_SECRET_TOKEN_XYZ",
        secret_body_sentinel,
    ):
        assert sentinel not in combined_logs


def test_root_uvicorn_filters_and_trace_id_sanitization_and_payload_bytes(
    client: TestClient, capsys: pytest.CaptureFixture[str]
):
    """Verifies configure_logging attaches SensitiveDataFilter to root/uvicorn/fastapi and sanitizes trace IDs."""
    from src.core.logging_config import SensitiveDataFilter
    from src.core.middleware import _resolve_trace_id

    configure_logging(level=logging.INFO)
    capsys.readouterr()

    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        target = logging.getLogger(name)
        assert any(isinstance(f, SensitiveDataFilter) for f in target.filters), (
            f"Logger '{name or 'root'}' missing SensitiveDataFilter"
        )

    assert _resolve_trace_id("bad\r\nFAKE_LOG", "corr").startswith("corr-")
    assert _resolve_trace_id("corr-valid-123", "corr") == "corr-valid-123"

    unsafe_corr = "invalid space sk-secret12345678901234567890"
    res = client.post(
        "/api/v1/sessions",
        json={"metadata": {"check": "payload_bytes"}},
        headers={"X-Correlation-ID": unsafe_corr},
    )
    assert res.status_code == 201
    returned_corr = res.headers.get("X-Correlation-ID", "")
    assert returned_corr.startswith("corr-")
    assert "sk-secret" not in returned_corr

    out = capsys.readouterr().out
    json_entries = [json.loads(line) for line in out.splitlines() if line.strip().startswith("{")]
    assert any(entry.get("correlation_id") == returned_corr and entry.get("payload_bytes", 0) > 0 for entry in json_entries)


