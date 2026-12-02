"""Week 4 Task 4: Tests for Redacted Logging and Sensitive Data Masking.

Ensures that logs NEVER expose:
1. Recognized, interim, revision, or final transcript text.
2. Raw or encoded audio payloads or byte streams.
3. API credentials, secret tokens, Bearer tokens, or passwords.

Verifies that safe diagnostic metadata (event types, sequence numbers, byte length, error codes)
remains accessible for debugging.
"""

from __future__ import annotations

import logging
from typing import Any, List
import pytest

from src.models.session import SessionState
from src.repositories.session_repository import InMemorySessionRepository
from src.schemas.audio import AudioChunk, AudioFormat
from voice_stt.accumulator import OrderedSegmentAccumulator
from voice_stt.fake_transcriber import DeterministicFakeTranscriber
from voice_stt.integration import AudioSTTBridge, BackendEventStreamBridge
from voice_stt.logging_utils import (
    RedactingLoggingFilter,
    get_redacted_logger,
    redact_sensitive_text,
    safe_chunk_log_data,
    safe_event_log_data,
)
from voice_stt.orchestrator import TranscriptionOrchestrator
from voice_stt.schemas import (
    STTErrorDetail,
    TranscriptEvent,
    TranscriptEventType,
    TranscriptSegment,
)


TRANSCRIPT_SECRET_MARKER_123 = "TRANSCRIPT_SECRET_MARKER_123_CONFIDENTIAL_USER_QUERY"
INTERIM_SECRET_MARKER_456 = "INTERIM_SECRET_MARKER_456_TENTATIVE_SPEECH"
FINAL_SECRET_MARKER_789 = "FINAL_SECRET_MARKER_789_COMMITTED_PASSWORD_UTTERANCE"
AUDIO_PAYLOAD_SECRET_MARKER = b"AUDIO_PAYLOAD_SECRET_MARKER_RAW_VOICE_SAMPLE_BYTES_999"
FAKE_API_KEY_SECRET_MARKER = "FAKE_API_KEY_SECRET_MARKER_sk-live-abcdef123456789012345678"


@pytest.fixture(autouse=True)
def configure_test_loggers(caplog: pytest.LogCaptureFixture) -> None:
    """Ensure STT loggers are configured at DEBUG level with RedactingLoggingFilter."""
    caplog.set_level(logging.DEBUG)
    for name in ("voice_stt.orchestrator", "voice_stt.accumulator", "voice_stt.integration"):
        logger = get_redacted_logger(name)
        logger.setLevel(logging.DEBUG)


class TestLoggingRedaction:
    """Automated tests proving logging does not expose transcript text or audio payloads."""

    def test_01_redact_sensitive_text_utility(self) -> None:
        """Verify standalone string redaction utility across all secret types."""
        raw_input = (
            f"Error with key {FAKE_API_KEY_SECRET_MARKER} and Bearer my_secret_token_abc.123 "
            f"and password=mySecretPassword and text {TRANSCRIPT_SECRET_MARKER_123}."
        )
        sanitized = redact_sensitive_text(raw_input)

        assert FAKE_API_KEY_SECRET_MARKER not in sanitized
        assert "my_secret_token_abc.123" not in sanitized
        assert "mySecretPassword" not in sanitized
        assert TRANSCRIPT_SECRET_MARKER_123 not in sanitized

        assert "[REDACTED_API_KEY]" in sanitized
        assert "Bearer [REDACTED_TOKEN]" in sanitized
        assert "password=[REDACTED_PASSWORD]" in sanitized
        assert "[REDACTED_TRANSCRIPT_TEXT]" in sanitized

    def test_02_safe_event_log_data_omits_transcript_text(self) -> None:
        """Verify safe_event_log_data omits text while preserving structural telemetry."""
        event = TranscriptEvent(
            event_id="evt-redact-1",
            event_type=TranscriptEventType.FINALIZATION,
            sequence_number=42,
            timestamp=12.345,
            session_id="session-redact",
            segment=TranscriptSegment(
                segment_id="seg-redact",
                start_time=1.0,
                end_time=2.5,
                text=FINAL_SECRET_MARKER_789,
                confidence=0.98,
                is_final=True,
            ),
        )

        safe_dict = safe_event_log_data(event)

        # Assert secret transcript text is never present
        assert FINAL_SECRET_MARKER_789 not in str(safe_dict)
        assert "text" not in safe_dict["segment"]

        # Assert safe metadata is present
        assert safe_dict["event_id"] == "evt-redact-1"
        assert safe_dict["session_id"] == "session-redact"
        assert safe_dict["sequence_number"] == 42
        assert safe_dict["event_type"] == "finalization"
        assert safe_dict["segment"]["confidence"] == 0.98
        assert safe_dict["segment"]["is_final"] is True
        assert safe_dict["segment"]["text_length"] == len(FINAL_SECRET_MARKER_789)

    def test_03_safe_chunk_log_data_omits_raw_bytes(self) -> None:
        """Verify safe_chunk_log_data omits byte payload while preserving size and format."""
        chunk = AudioChunk(
            sequence_id=7,
            timestamp=0.14,
            data=AUDIO_PAYLOAD_SECRET_MARKER,
            format=AudioFormat(sample_rate=16000, channels=1, sample_width=2),
            metadata={"session_id": "session-chunk-safe", "duration_ms": 20.0},
        )

        safe_dict = safe_chunk_log_data(chunk)

        # Assert raw audio bytes are completely omitted
        assert AUDIO_PAYLOAD_SECRET_MARKER.decode("latin1", errors="ignore") not in str(safe_dict)
        assert "data" not in safe_dict

        # Assert safe metadata is retained
        assert safe_dict["sequence_id"] == 7
        assert safe_dict["byte_length"] == len(AUDIO_PAYLOAD_SECRET_MARKER)
        assert safe_dict["sample_rate"] == 16000
        assert safe_dict["channels"] == 1
        assert safe_dict["session_id"] == "session-chunk-safe"

    def test_04_orchestrator_chunk_processing_logs_no_secrets(self, caplog: pytest.LogCaptureFixture) -> None:
        """Process chunks through orchestrator and assert no secret markers in logs."""
        session_id = "session-log-orch"

        # Create custom fake adapter that emits secret interim and final transcript text
        class SecretTextAdapter(DeterministicFakeTranscriber):
            def transcribe_chunk(self, chunk: Any, is_last: bool = False) -> List[TranscriptEvent]:
                evt_type = TranscriptEventType.FINAL if is_last else TranscriptEventType.INTERIM
                text = FINAL_SECRET_MARKER_789 if is_last else INTERIM_SECRET_MARKER_456
                return [
                    TranscriptEvent(
                        event_id=self._deterministic_uuid("test-sec"),
                        event_type=evt_type,
                        sequence_number=1,
                        timestamp=0.0,
                        session_id=session_id,
                        segment=TranscriptSegment(
                            segment_id="seg-sec",
                            start_time=0.0,
                            end_time=0.02,
                            text=text,
                            confidence=0.95,
                            is_final=is_last,
                        ),
                    )
                ]

        orchestrator = TranscriptionOrchestrator(
            adapter=SecretTextAdapter(),
            session_id=session_id,
        )

        chunk = AudioChunk(
            sequence_id=0,
            timestamp=0.0,
            data=AUDIO_PAYLOAD_SECRET_MARKER,
            format=AudioFormat(sample_rate=16000),
            metadata={"session_id": session_id},
        )

        orchestrator.process_chunk(chunk, is_last=False)
        orchestrator.process_chunk(chunk, is_last=True)

        logs = caplog.text

        # Assert no sensitive markers appear in logs
        assert INTERIM_SECRET_MARKER_456 not in logs
        assert FINAL_SECRET_MARKER_789 not in logs
        assert "AUDIO_PAYLOAD_SECRET_MARKER" not in logs

        # Assert safe metadata IS logged
        assert session_id in logs
        assert "event_type" in logs or "Processing audio chunk" in logs

    def test_05_error_logging_redacts_credentials(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify error logging sanitizes API keys and tokens in failed transcription paths."""
        session_id = "session-err-log"

        class FailingAuthAdapter(DeterministicFakeTranscriber):
            def transcribe_chunk(self, chunk: Any, is_last: bool = False) -> List[TranscriptEvent]:
                raise ConnectionError(f"Access denied for token Bearer secret_1234567890 and {FAKE_API_KEY_SECRET_MARKER}")

        orchestrator = TranscriptionOrchestrator(
            adapter=FailingAuthAdapter(),
            enable_fallback=False,
            session_id=session_id,
        )

        chunk = AudioChunk(
            sequence_id=0,
            timestamp=0.0,
            data=b"\x00" * 320,
            format=AudioFormat(sample_rate=16000),
            metadata={"session_id": session_id},
        )

        events = orchestrator.process_chunk(chunk, is_last=True)
        assert len(events) == 1
        assert events[0].event_type == TranscriptEventType.ERROR

        logs = caplog.text

        # Secrets must NOT appear in log
        assert "secret_1234567890" not in logs
        assert FAKE_API_KEY_SECRET_MARKER not in logs

        # Safe diagnostic info MUST appear
        assert "SERVICE_UNAVAILABLE" in logs or "Chunk transcription failed" in logs or "session-err-log" in logs
        assert session_id in logs

    def test_06_accumulator_logging_omits_transcript_text(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify OrderedSegmentAccumulator logs do not leak segment text."""
        acc = OrderedSegmentAccumulator(session_id="session-acc-log")

        event = TranscriptEvent(
            event_id="evt-acc-sec",
            event_type=TranscriptEventType.INTERIM,
            sequence_number=1,
            timestamp=0.0,
            session_id="session-acc-log",
            segment=TranscriptSegment(
                segment_id="seg-1",
                start_time=0.0,
                end_time=0.02,
                text=TRANSCRIPT_SECRET_MARKER_123,
                confidence=0.88,
                is_final=False,
            ),
        )

        acc.ingest_event(event)
        acc.clear_interim()

        logs = caplog.text
        assert TRANSCRIPT_SECRET_MARKER_123 not in logs
        assert "evt-acc-sec" in logs or "session-acc-log" in logs

    def test_07_backend_bridge_logging_omits_transcript_and_audio(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify BackendEventStreamBridge logs safe metadata without exposing payload text."""
        repo = InMemorySessionRepository()
        repo.create(session_id="session-bridge-sec")
        repo.transition(session_id="session-bridge-sec", to_state=SessionState.ACTIVE)

        bridge = BackendEventStreamBridge(repository=repo, session_id="session-bridge-sec")

        event = TranscriptEvent(
            event_id="evt-bridge-sec",
            event_type=TranscriptEventType.FINALIZATION,
            sequence_number=1,
            timestamp=0.0,
            session_id="session-bridge-sec",
            segment=TranscriptSegment(
                segment_id="seg-bridge",
                start_time=0.0,
                end_time=0.04,
                text=FINAL_SECRET_MARKER_789,
                confidence=0.99,
                is_final=True,
            ),
        )

        bridge.publish_event(event)

        logs = caplog.text
        assert FINAL_SECRET_MARKER_789 not in logs
        assert "evt-bridge-sec" in logs or "session-bridge-sec" in logs


class TestRealisticPayloadLoggingSecurity:
    """Comprehensive tests proving that raw transcript text and audio payloads never enter log sinks.

    The primary security architecture guarantees that raw text and audio bytes are never passed into
    log messages (using safe metadata extractors `safe_event_log_data` and `safe_chunk_log_data`).
    """

    def test_08_ordinary_conversational_sentence_omitted_from_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify ordinary conversational utterances never enter logs while metadata is recorded."""
        conversational_text = "Good morning, how can I reschedule my appointment for Tuesday?"
        session_id = "session-conv-log"
        acc = OrderedSegmentAccumulator(session_id=session_id)

        event = TranscriptEvent(
            event_id="evt-conv-001",
            event_type=TranscriptEventType.FINALIZATION,
            sequence_number=1,
            timestamp=1.0,
            session_id=session_id,
            segment=TranscriptSegment(
                segment_id="seg-conv-001",
                start_time=0.0,
                end_time=1.8,
                text=conversational_text,
                confidence=0.96,
                is_final=True,
            ),
        )

        acc.ingest_event(event)

        logs = caplog.text
        # Raw conversational text MUST NOT appear anywhere in logs
        assert conversational_text not in logs
        assert "Good morning" not in logs
        assert "reschedule" not in logs

        # Safe metadata MUST be present
        assert session_id in logs
        assert "evt-conv-001" in logs
        assert f"'text_length': {len(conversational_text)}" in logs or f'"text_length": {len(conversational_text)}' in logs

    def test_09_fictional_card_number_omitted_from_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify fictional payment card numbers never leak into log messages."""
        fictional_card_utterance = "My card number is 4111 2222 3333 4444 expiration 12/28"
        session_id = "session-card-log"
        orch = TranscriptionOrchestrator(session_id=session_id)
        orch.initialize(session_id=session_id)

        card_event = TranscriptEvent(
            event_id="evt-card-001",
            event_type=TranscriptEventType.FINALIZATION,
            sequence_number=1,
            timestamp=2.0,
            session_id=session_id,
            segment=TranscriptSegment(
                segment_id="seg-card-001",
                start_time=0.0,
                end_time=2.0,
                text=fictional_card_utterance,
                confidence=0.94,
                is_final=True,
            ),
        )

        orch.accumulator.ingest_event(card_event)

        logs = caplog.text
        assert "4111 2222 3333 4444" not in logs
        assert "card number" not in logs
        assert session_id in logs
        assert "evt-card-001" in logs

    def test_10_email_like_string_omitted_from_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify email addresses spoken in transcription never enter log messages."""
        email_utterance = "Please send the report to test.support.user@example.com by noon"
        session_id = "session-email-log"
        acc = OrderedSegmentAccumulator(session_id=session_id)

        email_event = TranscriptEvent(
            event_id="evt-email-001",
            event_type=TranscriptEventType.FINALIZATION,
            sequence_number=1,
            timestamp=0.5,
            session_id=session_id,
            segment=TranscriptSegment(
                segment_id="seg-email-001",
                start_time=0.0,
                end_time=1.5,
                text=email_utterance,
                confidence=0.92,
                is_final=True,
            ),
        )

        acc.ingest_event(email_event)

        logs = caplog.text
        assert "test.support.user@example.com" not in logs
        assert "send the report" not in logs
        assert session_id in logs

    def test_11_sentence_containing_fictional_secret_omitted_from_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify sentences with secrets or credentials never enter log messages."""
        secret_utterance = "My secret password is CorrectHorseBatteryStaple and key is sk-live-user-secret-99998888"
        session_id = "session-sec-log"
        acc = OrderedSegmentAccumulator(session_id=session_id)

        secret_event = TranscriptEvent(
            event_id="evt-secret-phrase",
            event_type=TranscriptEventType.FINALIZATION,
            sequence_number=1,
            timestamp=0.8,
            session_id=session_id,
            segment=TranscriptSegment(
                segment_id="seg-sec-phrase",
                start_time=0.0,
                end_time=1.2,
                text=secret_utterance,
                confidence=0.97,
                is_final=True,
            ),
        )

        acc.ingest_event(secret_event)

        logs = caplog.text
        assert "CorrectHorseBatteryStaple" not in logs
        assert "password" not in logs
        assert "sk-live-user-secret-99998888" not in logs
        assert session_id in logs

    def test_12_synthetic_raw_audio_payload_bytes_omitted_from_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        """Verify synthetic raw audio bytes never enter log messages; byte length is recorded instead."""
        synthetic_raw_bytes = b"\xde\xad\xbe\xef\xca\xfe\xba\xbe" * 40  # 320 bytes
        chunk = AudioChunk(
            sequence_id=77,
            timestamp=1.5,
            data=synthetic_raw_bytes,
            format=AudioFormat(sample_rate=16000, channels=1),
            metadata={"session_id": "session-audio-log"},
        )

        orch = TranscriptionOrchestrator(session_id="session-audio-log")
        orch.initialize(session_id="session-audio-log")
        orch.process_chunk(chunk, is_last=False)

        logs = caplog.text
        # Byte representation or hex MUST NOT appear in logs
        assert "deadbeef" not in logs.lower()
        assert "\\xde\\xad" not in logs
        assert "cafebabe" not in logs.lower()

        # Safe metadata MUST appear
        assert "'byte_length': '320'" in logs or "'byte_length': 320" in logs or '"byte_length": 320' in logs
        assert "sequence_id" in logs
        assert "session-audio-log" in logs

    def test_13_exception_and_fallback_logging_does_not_leak_sensitive_content(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Verify exception and fallback logs sanitize error messages and credentials."""
        session_id = "session-fallback-sec"
        sensitive_error_msg = "Cloud 429 quota reached for key sk-live-canary-key-9999888877776666 with Bearer token_secret_xyz"

        class FailingCloudAdapter(DeterministicFakeTranscriber):
            def transcribe_chunk(self, chunk: Any, is_last: bool = False) -> List[TranscriptEvent]:
                raise ConnectionError(sensitive_error_msg)

        orch = TranscriptionOrchestrator(
            adapter=FailingCloudAdapter(),
            enable_fallback=True,
            session_id=session_id,
        )
        orch.initialize(session_id=session_id)

        dummy_chunk = AudioChunk(
            sequence_id=0,
            timestamp=0.0,
            data=b"\x00" * 320,
            format=AudioFormat(sample_rate=16000),
            metadata={"session_id": session_id},
        )

        events = orch.process_chunk(dummy_chunk, is_last=True)
        assert orch.is_fallback_active is True
        assert len(events) > 0

        logs = caplog.text
        # Secrets MUST be sanitized from all fallback logs
        assert "sk-live-canary-key-9999888877776666" not in logs
        assert "token_secret_xyz" not in logs
        assert "session-fallback-sec" in logs
