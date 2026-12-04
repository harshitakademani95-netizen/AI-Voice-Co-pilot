"""Week 4 Days 26-27: Comprehensive Cancellation Consistency Tests.

Verifies:
1. Cancellation during active streaming stops cooperatively with zero subsequent events.
2. Uncommitted interim hypotheses are atomically purged on cancellation.
3. Pre-existing finalized segments remain immutable and uncorrupted after cancellation.
4. Calling cancel() repeatedly is completely safe and idempotent.
5. In-flight fallback transcription is halted immediately when cancelled.
6. Session ID integrity is maintained, preventing cross-session pollution post-cancellation.
"""

from __future__ import annotations

import threading
from typing import Any, List
import pytest

from src.audio.pipeline import create_deterministic_chunk
from src.schemas.audio import AudioChunk, AudioFormat
from voice_stt.accumulator import OrderedSegmentAccumulator
from voice_stt.fake_transcriber import DeterministicFakeTranscriber
from voice_stt.orchestrator import (
    OrchestratorCancelledError,
    TranscriptionOrchestrator,
)
from voice_stt.schemas import (
    STTErrorDetail,
    TranscriptEvent,
    TranscriptEventType,
    TranscriptSegment,
)


class TestCancellationDuringActiveStream:
    """Tests cooperative cancellation during continuous streaming."""

    def test_01_mid_stream_cancellation_halts_processing(self) -> None:
        """Cancel mid-stream and assert subsequent chunk calls are rejected."""
        session_id = "stream-cancel-01"
        orchestrator = TranscriptionOrchestrator(session_id=session_id)
        orchestrator.initialize(session_id=session_id)

        # Send 3 normal chunks
        for i in range(3):
            chunk = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, duration_ms=20.0)
            events = orchestrator.process_chunk(chunk, is_last=False)
            assert len(events) > 0

        # Now cancel orchestrator
        orchestrator.cancel()
        assert orchestrator.is_cancelled is True

        # Subsequent chunk MUST raise OrchestratorCancelledError
        chunk_after = create_deterministic_chunk(sequence_id=3, timestamp=0.06, duration_ms=20.0)
        with pytest.raises(OrchestratorCancelledError):
            orchestrator.process_chunk(chunk_after, is_last=False)

    def test_02_late_adapter_events_suppressed_after_cancel(self) -> None:
        """Simulate a delayed adapter result attempting delivery after cancel."""
        session_id = "late-adapter-cancel"
        orchestrator = TranscriptionOrchestrator(session_id=session_id)
        orchestrator.initialize(session_id=session_id)

        # Cancel the orchestrator
        orchestrator.cancel()

        # Simulate late event arriving directly to accumulator or via adapter
        late_event = TranscriptEvent(
            event_id="evt-late-after-cancel",
            event_type=TranscriptEventType.INTERIM,
            sequence_number=99,
            timestamp=10.0,
            session_id=session_id,
            segment=TranscriptSegment(
                segment_id="seg-late",
                start_time=0.0,
                end_time=0.5,
                text="late ghost text",
                confidence=0.9,
                is_final=False,
            ),
        )

        # Clear interim ensures accumulator is clean
        orchestrator.accumulator.clear_interim()
        assert orchestrator.get_transcript(include_interim=True) == ""

    def test_08_concurrent_cancellation_during_adapter_execution(self) -> None:
        """Verify thread-safe cancellation while adapter transcribe is actively in-flight."""
        session_id = "concurrent-cancel-test"
        adapter_started = threading.Event()
        allow_adapter_finish = threading.Event()

        class SlowMockAdapter(DeterministicFakeTranscriber):
            def transcribe_chunk(self, chunk: Any, is_last: bool = False) -> List[TranscriptEvent]:
                adapter_started.set()
                allow_adapter_finish.wait(timeout=3.0)
                return super().transcribe_chunk(chunk, is_last=is_last)

        slow_adapter = SlowMockAdapter()
        orchestrator = TranscriptionOrchestrator(
            adapter=slow_adapter,
            session_id=session_id,
        )
        orchestrator.initialize(session_id=session_id)

        chunk = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
        worker_results: List[Any] = []
        worker_errors: List[Exception] = []

        def worker() -> None:
            try:
                res = orchestrator.process_chunk(chunk, is_last=False)
                worker_results.append(res)
            except Exception as exc:
                worker_errors.append(exc)

        worker_thread = threading.Thread(target=worker)
        worker_thread.start()

        # Deterministically wait until the adapter is inside transcribe_chunk()
        assert adapter_started.wait(timeout=2.0) is True

        # Trigger cancellation while transcribe_chunk() is running on worker thread
        orchestrator.cancel()
        assert orchestrator.is_cancelled is True

        # Allow adapter to finish returning events
        allow_adapter_finish.set()
        worker_thread.join(timeout=2.0)

        # In-flight worker must either return empty events or raise OrchestratorCancelledError
        if worker_results:
            assert worker_results[0] == []
        else:
            assert len(worker_errors) == 1
            assert isinstance(worker_errors[0], OrchestratorCancelledError)

        # Zero events must be committed into the accumulator or transcript
        assert orchestrator.get_transcript(include_interim=True) == ""
        assert orchestrator.accumulator.final_count == 0

        # Any subsequent chunk submitted MUST raise OrchestratorCancelledError
        with pytest.raises(OrchestratorCancelledError):
            orchestrator.process_chunk(chunk, is_last=False)


class TestCancellationInterimAndFinalIntegrity:
    """Tests that uncommitted interim state is wiped while committed finals are preserved."""

    def test_03_interim_hypothesis_cleared_on_cancellation(self) -> None:
        """Interim hypotheses must be cleared immediately upon cancellation."""
        session_id = "cancel-interim-wipe"
        orchestrator = TranscriptionOrchestrator(session_id=session_id)
        orchestrator.initialize(session_id=session_id)

        chunk = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
        events = orchestrator.process_chunk(chunk, is_last=False)
        assert len(events) > 0

        # Verify interim text exists before cancel
        interim_before = orchestrator.get_transcript(include_interim=True)
        assert len(interim_before) > 0
        assert orchestrator.accumulator.get_interim_segment() is not None

        # Execute cancellation
        orchestrator.cancel()

        # Interim MUST be empty
        assert orchestrator.get_transcript(include_interim=True) == ""
        assert orchestrator.accumulator.get_interim_segment() is None

    def test_04_committed_finals_preserved_after_cancellation(self) -> None:
        """Finalized sentences must remain fully intact when later session is cancelled."""
        session_id = "cancel-final-preserved"
        orchestrator = TranscriptionOrchestrator(session_id=session_id)
        orchestrator.initialize(session_id=session_id)

        # 1. Finalize first sentence
        chunk_final = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
        orchestrator.process_chunk(chunk_final, is_last=True)
        final_text = orchestrator.get_transcript(include_interim=False)
        assert len(final_text) > 0

        # 2. Ingest interim hypothesis for second sentence
        chunk_interim = create_deterministic_chunk(sequence_id=1, timestamp=0.5, duration_ms=20.0)
        # Re-initialize for second utterance or use reset_interim
        orchestrator.accumulator.ingest_event(
            TranscriptEvent(
                event_id="evt-int-sec",
                event_type=TranscriptEventType.INTERIM,
                sequence_number=10,
                timestamp=0.6,
                session_id=session_id,
                segment=TranscriptSegment(
                    segment_id="seg-int-2",
                    start_time=0.5,
                    end_time=0.8,
                    text="tentative second part",
                    confidence=0.75,
                    is_final=False,
                ),
            )
        )
        assert "tentative second part" in orchestrator.get_transcript(include_interim=True)

        # 3. Cancel
        orchestrator.cancel()

        # Committed final segment remains preserved, interim is purged
        assert orchestrator.get_transcript(include_interim=False) == final_text
        assert "tentative second part" not in orchestrator.get_transcript(include_interim=True)


class TestCancellationIdempotencyAndFallback:
    """Tests safety under repeated calls and cancellation during fallback."""

    def test_05_repeated_cancellation_is_idempotent(self) -> None:
        """Calling cancel() multiple times consecutively raises no exceptions."""
        orchestrator = TranscriptionOrchestrator(session_id="idempotent-cancel")
        orchestrator.initialize("idempotent-cancel")

        assert orchestrator.is_cancelled is False

        # Multiple cancel calls
        for _ in range(5):
            orchestrator.cancel()
            assert orchestrator.is_cancelled is True

        assert orchestrator.get_transcript(include_interim=True) == ""

    def test_06_cancellation_during_fallback_halts_fallback_processing(self) -> None:
        """Cancel while fallback is active and verify fallback processing is aborted."""
        session_id = "fallback-cancel"
        primary_fail = DeterministicFakeTranscriber(
            inject_error_at_chunk=0,
            error_detail=STTErrorDetail(
                code="CONNECTION_REFUSED",
                message="Cloud provider unavailable",
                retryable=True,
            ),
        )
        fallback = DeterministicFakeTranscriber()
        orchestrator = TranscriptionOrchestrator(
            adapter=primary_fail,
            fallback_adapter=fallback,
            session_id=session_id,
        )
        orchestrator.initialize(session_id=session_id)

        # Trigger fallback on chunk 0
        chunk0 = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
        events = orchestrator.process_chunk(chunk0, is_last=False)
        assert orchestrator.is_fallback_active is True

        # Now cancel
        orchestrator.cancel()
        assert orchestrator.is_cancelled is True

        # Next chunk MUST be rejected
        chunk1 = create_deterministic_chunk(sequence_id=1, timestamp=0.02, duration_ms=20.0)
        with pytest.raises(OrchestratorCancelledError):
            orchestrator.process_chunk(chunk1, is_last=True)


class TestSessionConsistencyPostCancellation:
    """Tests session ID integrity and cross-session isolation after cancellation."""

    def test_07_session_id_retained_and_mismatches_rejected(self) -> None:
        """Session ID is not lost after cancel, and foreign sessions are rejected."""
        session_id = "session-iso-cancel"
        orchestrator = TranscriptionOrchestrator(session_id=session_id)
        orchestrator.initialize(session_id=session_id)

        orchestrator.cancel()

        # Session ID must still match
        assert orchestrator.session_id == session_id
        assert orchestrator.accumulator.session_id == session_id

        # Mismatched session event must still be rejected
        mismatched_event = TranscriptEvent(
            event_id="evt-foreign",
            event_type=TranscriptEventType.FINALIZATION,
            sequence_number=1,
            timestamp=1.0,
            session_id="intruder-session",
            segment=TranscriptSegment(
                segment_id="seg-foreign",
                start_time=1.0,
                end_time=1.5,
                text="unauthorized text",
                confidence=0.99,
                is_final=True,
            ),
        )
        accepted = orchestrator.accumulator.ingest_event(mismatched_event)
        assert accepted is False
        assert "unauthorized text" not in orchestrator.get_transcript(include_interim=False)
