"""Pytest fixtures for AI Voice Co-Pilot: STT pipeline and Backend tests."""
from pathlib import Path
import sys

_project_dir = Path(__file__).resolve().parent.parent
_src_dir = _project_dir / "src"
if str(_src_dir) not in sys.path:
    sys.path.insert(0, str(_src_dir))
if str(_project_dir) not in sys.path:
    sys.path.insert(0, str(_project_dir))

import os
from typing import List
import pytest
from starlette.testclient import TestClient

from src.app import create_app
from src.core.idempotency import idempotency_manager
from src.core.security import rate_limiter
from src.repositories.approval_repository import approval_repository
from src.repositories.session_repository import session_repository

# Isolated test-only credentials injected before test modules import server/auth.
_TEST_AUTH_DEFAULTS = {
    "W4_REVIEWER_PASSWORD": "local-reviewer-pass",
    "W4_ADMIN_PASSWORD": "local-admin-pass",
    "W4_VIEWER_PASSWORD": "local-viewer-pass",
}
for _k, _v in _TEST_AUTH_DEFAULTS.items():
    os.environ.setdefault(_k, _v)


@pytest.fixture(scope="session", autouse=True)
def configure_test_auth_credentials():
    """
    Inject isolated test-only credentials into os.environ for pytest runs so
    production code (src/core/auth.py, server.py) never carries hardcoded passwords.
    """
    previous = {k: os.environ.get(k) for k in _TEST_AUTH_DEFAULTS}
    for k, v in _TEST_AUTH_DEFAULTS.items():
        os.environ.setdefault(k, v)
    try:
        yield
    finally:
        for k, orig in previous.items():
            if orig is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig

try:
    from voice_stt.schemas import (
        AudioChunk,
        STTErrorDetail,
        TranscriptEvent,
        TranscriptEventType,
        TranscriptSegment,
        WordTiming,
    )
except ImportError:
    pass


# ---------------------------------------------------------------------------
# Backend & Sessions Workstream (W5) Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def short_stream_timeout(request, monkeypatch):
    """Sets short STREAM_TIMEOUT_SECONDS for streaming tests so idle streams close promptly."""
    fspath = getattr(request.node, "fspath", None)
    test_path = str(fspath) if fspath else ""
    if any(tag in test_path for tag in ("week2", "week4", "sessions", "reconnect", "concurrency", "malformed")):
        monkeypatch.setenv("STREAM_TIMEOUT_SECONDS", "1")


@pytest.fixture(autouse=True)
def bounded_test_watchdog(request):
    """Provides a lightweight 10-second duration check when pytest-timeout is not installed locally."""
    import time

    marker = request.node.get_closest_marker("timeout")
    limit_sec = float(marker.args[0]) if marker and marker.args else 10.0
    started = time.monotonic()
    yield
    elapsed = time.monotonic() - started
    try:
        import pytest_timeout  # noqa: F401
    except ImportError:
        if elapsed > limit_sec:
            pytest.fail(f"Test '{request.node.nodeid}' exceeded {limit_sec}s timeout bound ({elapsed:.2f}s).")


@pytest.fixture(autouse=True)
def clean_repository():
    """Ensures clean in-memory repositories, idempotency, rate limiters and gateway singletons before each test."""
    session_repository.clear()
    idempotency_manager.clear()
    approval_repository.clear()
    rate_limiter.reset()
    try:
        from src.gateways import service as gw_service_mod
        from src.gateways import workflow_gateway as wf_gw_mod
        gw_service_mod._gateway_service_instance = None
        wf_gw_mod._workflow_gateway_instance = None
    except ImportError:
        pass
    yield
    session_repository.clear()
    idempotency_manager.clear()
    approval_repository.clear()
    rate_limiter.reset()
    try:
        from src.gateways import service as gw_service_mod
        from src.gateways import workflow_gateway as wf_gw_mod
        gw_service_mod._gateway_service_instance = None
        wf_gw_mod._workflow_gateway_instance = None
    except ImportError:
        pass


@pytest.fixture
def client():
    """Provides a TestClient instance for testing backend routes."""
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# STT Pipeline Workstream (W2) Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_audio_bytes() -> bytes:
    """Deterministic 16kHz 16-bit mono PCM simulated audio slice (100ms = 3200 bytes)."""
    return b"\x00\x01\x00\x02" * 800


@pytest.fixture
def sample_audio_chunks(sample_audio_bytes: bytes) -> List["AudioChunk"]:
    """Series of 5 consecutive audio chunks."""
    from voice_stt.schemas import AudioChunk
    chunks = []
    for i in range(5):
        chunks.append(
            AudioChunk(
                sequence_id=i,
                timestamp=i * 0.1,
                data=sample_audio_bytes,
                metadata={"chunk_id": f"chunk-{i:03d}", "duration_ms": 100.0, "is_last": (i == 4)},
            )
        )
    return chunks


@pytest.fixture
def valid_interim_segment() -> "TranscriptSegment":
    """A valid interim transcript segment."""
    from voice_stt.schemas import TranscriptSegment
    return TranscriptSegment(
        segment_id="seg-interim-001",
        text="Why is this application",
        start_time=0.0,
        end_time=0.8,
        confidence=0.85,
        is_final=False,
        language="en",
    )


@pytest.fixture
def valid_final_segment() -> "TranscriptSegment":
    """A valid finalized transcript segment with word timings."""
    from voice_stt.schemas import TranscriptSegment, WordTiming
    return TranscriptSegment(
        segment_id="seg-final-001",
        text="Why is this application showing this error?",
        start_time=0.0,
        end_time=1.5,
        confidence=0.97,
        is_final=True,
        language="en",
        words=[
            WordTiming(word="Why", start_time=0.0, end_time=0.2, confidence=0.98),
            WordTiming(word="is", start_time=0.2, end_time=0.4, confidence=0.97),
            WordTiming(word="this", start_time=0.4, end_time=0.6, confidence=0.96),
            WordTiming(word="application", start_time=0.6, end_time=0.9, confidence=0.98),
            WordTiming(word="showing", start_time=0.9, end_time=1.1, confidence=0.95),
            WordTiming(word="this", start_time=1.1, end_time=1.25, confidence=0.96),
            WordTiming(word="error?", start_time=1.25, end_time=1.5, confidence=0.99),
        ],
    )


@pytest.fixture
def out_of_order_segments() -> List["TranscriptSegment"]:
    """Three final segments emitted intentionally out of chronological order."""
    from voice_stt.schemas import TranscriptSegment
    seg_1 = TranscriptSegment(
        segment_id="seg-part-1",
        text="First sentence.",
        start_time=0.0,
        end_time=1.0,
        confidence=0.95,
        is_final=True,
        language="en",
    )
    seg_2 = TranscriptSegment(
        segment_id="seg-part-2",
        text="Second sentence.",
        start_time=1.0,
        end_time=2.0,
        confidence=0.94,
        is_final=True,
        language="en",
    )
    seg_3 = TranscriptSegment(
        segment_id="seg-part-3",
        text="Third sentence.",
        start_time=2.0,
        end_time=3.0,
        confidence=0.96,
        is_final=True,
        language="en",
    )
    return [seg_2, seg_3, seg_1]


@pytest.fixture
def sample_error_event() -> "TranscriptEvent":
    """An event representing an STT processing failure."""
    from voice_stt.schemas import TranscriptEvent, TranscriptEventType, STTErrorDetail
    return TranscriptEvent(
        event_id="err-event-001",
        event_type=TranscriptEventType.ERROR,
        sequence_number=10,
        timestamp=1.23,
        error=STTErrorDetail(
            code="MICROPHONE_DROPOUT",
            message="Audio buffer underrun detected during ingestion.",
            retryable=True,
            details={"buffer_size": 0},
        ),
    )
