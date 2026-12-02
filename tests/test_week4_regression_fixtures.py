"""Week 4 Regression Tests for Canonical Named Fixtures A through F.

Reuses the canonical Week 2 named demonstration and resilience fixtures:
- Fixture A: Normal Multi-Segment Transcript (Student Developer)
- Fixture B: Interim-to-Final Lifecycle (Research Student)
- Fixture C: Out-of-Order Delivery (General User)
- Fixture D: Duplicate Delivery (System Monitor)
- Fixture E: Invalid Payload Rejection (Fault Injection)
- Fixture F: Simulated Adapter Failure & Clean Recovery (Resilience Tester)

Ensures that Week 4 hardening preserves 100% backward compatibility with all
fixture contracts, event sequences, session associations, and finalization behaviors.
"""

from __future__ import annotations

from typing import Any, List
import pytest

from src.audio.pipeline import create_deterministic_chunk
from src.schemas.audio import AudioChunk
from voice_stt.accumulator import OrderedSegmentAccumulator
from voice_stt.adapter import STTAdapterState
from voice_stt.fake_transcriber import DeterministicFakeTranscriber
from voice_stt.fixtures import (
    FIXTURE_REGISTRY,
    STTFixture,
    get_fixture,
)
from voice_stt.orchestrator import TranscriptionOrchestrator
from voice_stt.schemas import (
    STTValidationError,
    TranscriptEvent,
    TranscriptEventType,
    TranscriptSegment,
)


class TestWeek4CanonicalRegressionFixtures:
    """Verifies all six canonical named fixtures (A-F) execute through the STT pipeline."""

    def test_fixture_a_normal_multi_segment_transcription(self) -> None:
        """Fixture A: Normal Multi-Segment Transcript ('Why is this application showing this error?')."""
        fix_a = get_fixture("A")
        assert fix_a.fixture_id == "A"
        session_id = "session-fix-a"

        adapter = DeterministicFakeTranscriber(fixture=fix_a)
        orchestrator = TranscriptionOrchestrator(
            adapter=adapter,
            session_id=session_id,
        )
        orchestrator.initialize(session_id=session_id)

        # Feed 2 audio chunks to drain the 2 fixture events
        chunk1 = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
        chunk2 = create_deterministic_chunk(sequence_id=1, timestamp=0.8, duration_ms=20.0)

        events1 = orchestrator.process_chunk(chunk1, is_last=False)
        events2 = orchestrator.process_chunk(chunk2, is_last=True)

        all_events = events1 + events2
        assert len(all_events) == 2
        assert all(e.event_type == TranscriptEventType.FINAL for e in all_events)

        # Verify final committed transcript matches expected fixture output
        committed_transcript = orchestrator.get_transcript(include_interim=False)
        assert committed_transcript == fix_a.expected_transcript
        assert "Why is this application" in committed_transcript
        assert "showing this error?" in committed_transcript

        # Verify session ID was preserved and populated across events and accumulator
        assert orchestrator.session_id == session_id
        assert orchestrator.accumulator.session_id == session_id
        assert all(e.session_id == session_id for e in all_events)

        # Verify strictly chronological segment ordering
        final_segments = orchestrator.accumulator.get_final_segments()
        assert len(final_segments) == 2
        assert final_segments[0].start_time < final_segments[1].start_time

    def test_fixture_b_interim_to_final_lifecycle(self) -> None:
        """Fixture B: Interim-to-Final Lifecycle ('Explain the methodology shown on this page.')."""
        fix_b = get_fixture("B")
        assert fix_b.fixture_id == "B"
        session_id = "session-fix-b"

        adapter = DeterministicFakeTranscriber(fixture=fix_b)
        orchestrator = TranscriptionOrchestrator(
            adapter=adapter,
            session_id=session_id,
        )
        orchestrator.initialize(session_id=session_id)

        # Feed 4 chunks: 3 interim events followed by 1 final event
        chunks = [
            create_deterministic_chunk(sequence_id=i, timestamp=i * 0.3, duration_ms=20.0)
            for i in range(4)
        ]

        # Chunk 0 -> interim "Explain"
        evts0 = orchestrator.process_chunk(chunks[0], is_last=False)
        assert len(evts0) == 1
        assert evts0[0].event_type == TranscriptEventType.INTERIM
        assert orchestrator.get_transcript(include_interim=True) == "Explain"
        assert orchestrator.get_transcript(include_interim=False) == ""

        # Chunk 1 -> interim "Explain the methodology"
        evts1 = orchestrator.process_chunk(chunks[1], is_last=False)
        assert len(evts1) == 1
        assert evts1[0].event_type == TranscriptEventType.INTERIM
        assert orchestrator.get_transcript(include_interim=True) == "Explain the methodology"

        # Chunk 2 -> interim "Explain the methodology shown on"
        evts2 = orchestrator.process_chunk(chunks[2], is_last=False)
        assert len(evts2) == 1
        assert evts2[0].event_type == TranscriptEventType.INTERIM

        # Chunk 3 -> FINAL segment
        evts3 = orchestrator.process_chunk(chunks[3], is_last=True)
        assert len(evts3) == 1
        assert evts3[0].event_type == TranscriptEventType.FINAL

        # Interim hypothesis must be cleared and final segment committed
        assert orchestrator.accumulator.get_interim_segment() is None
        assert orchestrator.get_transcript(include_interim=False) == fix_b.expected_transcript

    def test_fixture_c_out_of_order_arrival_reconciliation(self) -> None:
        """Fixture C: Out-of-Order Delivery (segments 2, 3, 1 sorted into 1, 2, 3)."""
        fix_c = get_fixture("C")
        assert fix_c.fixture_id == "C"
        session_id = "session-fix-c"

        adapter = DeterministicFakeTranscriber(fixture=fix_c)
        orchestrator = TranscriptionOrchestrator(
            adapter=adapter,
            session_id=session_id,
        )
        orchestrator.initialize(session_id=session_id)

        # Process 3 chunks to ingest segments arriving in disordered sequence [2, 3, 1]
        for i in range(3):
            c = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.1, duration_ms=20.0)
            orchestrator.process_chunk(c, is_last=(i == 2))

        # Reconstructed transcript must be sorted strictly by audio timestamps
        committed_transcript = orchestrator.get_transcript(include_interim=False)
        assert committed_transcript == fix_c.expected_transcript
        assert committed_transcript == "Find my project report I downloaded yesterday afternoon."

        # Accumulator must report out of order reordering telemetry
        summary = orchestrator.accumulator.get_summary()
        assert summary["out_of_order_reordered"] >= 1
        assert orchestrator.accumulator.out_of_order_count >= 1
        final_segs = orchestrator.accumulator.get_final_segments()
        assert final_segs[0].text == "Find my project"
        assert final_segs[1].text == "report I downloaded"
        assert final_segs[2].text == "yesterday afternoon."

    def test_fixture_d_duplicate_delivery_suppression(self) -> None:
        """Fixture D: Duplicate Delivery (repeated segment 1 suppressed without duplication)."""
        fix_d = get_fixture("D")
        assert fix_d.fixture_id == "D"
        session_id = "session-fix-d"

        adapter = DeterministicFakeTranscriber(fixture=fix_d)
        orchestrator = TranscriptionOrchestrator(
            adapter=adapter,
            session_id=session_id,
        )
        orchestrator.initialize(session_id=session_id)

        # Process 3 chunks (chunk 0: seg 1, chunk 1: duplicate of seg 1, chunk 2: seg 2)
        for i in range(3):
            c = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.1, duration_ms=20.0)
            orchestrator.process_chunk(c, is_last=(i == 2))

        # Transcript must contain segment 1 exactly once
        committed_transcript = orchestrator.get_transcript(include_interim=False)
        assert committed_transcript == fix_d.expected_transcript
        assert committed_transcript == "Check service status. All systems operational."
        assert committed_transcript.count("Check service status.") == 1

        summary = orchestrator.accumulator.get_summary()
        assert summary["duplicates_suppressed"] >= 1

    def test_fixture_e_invalid_payload_rejection_and_isolation(self) -> None:
        """Fixture E: Invalid Payload Rejection (inverted boundaries and out-of-bounds confidence)."""
        fix_e = get_fixture("E")
        assert fix_e.fixture_id == "E"
        session_id = "session-fix-e"

        accumulator = OrderedSegmentAccumulator(session_id=session_id)

        # 1. Ingest baseline valid event (bound to matching session_id)
        valid_evt = fix_e.events[0].model_copy(update={"session_id": session_id})
        accepted = accumulator.ingest_event(valid_evt)
        assert accepted is True
        assert accumulator.get_full_transcript() == "Baseline valid segment."

        # 2. Ingest invalid raw payload (inverted timestamps: start=5.0, end=2.0)
        invalid_raw = fix_e.raw_invalid_payload
        assert invalid_raw is not None

        # Instantiating TranscriptSegment with inverted boundaries or out-of-bounds confidence raises validation error
        with pytest.raises((STTValidationError, ValueError)) as exc_info:
            TranscriptSegment(
                segment_id="invalid-seg",
                start_time=invalid_raw["start_time"],
                end_time=invalid_raw["end_time"],
                text=invalid_raw["text"],
                confidence=invalid_raw["confidence"],
                is_final=invalid_raw["is_final"],
            )

        # Verify accumulator remains completely uncorrupted with baseline transcript intact
        assert accumulator.get_full_transcript() == "Baseline valid segment."
        assert accumulator.final_count == 1

    def test_fixture_f_simulated_failure_and_clean_recovery(self) -> None:
        """Fixture F: Simulated Adapter Failure & Pipeline Reset Recovery."""
        fix_f = get_fixture("F")
        assert fix_f.fixture_id == "F"
        session_id = "session-fix-f"

        adapter = DeterministicFakeTranscriber(fixture=fix_f)
        orchestrator = TranscriptionOrchestrator(
            adapter=adapter,
            session_id=session_id,
        )
        orchestrator.initialize(session_id=session_id)

        # Chunk 0 -> emits segment 1
        chunk0 = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
        evts0 = orchestrator.process_chunk(chunk0, is_last=False)
        assert len(evts0) == 1
        assert evts0[0].event_type == TranscriptEventType.FINAL
        assert orchestrator.get_transcript(include_interim=False) == "Transcription started cleanly."

        # Chunk 1 -> emits simulated error event
        chunk1 = create_deterministic_chunk(sequence_id=1, timestamp=0.5, duration_ms=20.0)
        evts1 = orchestrator.process_chunk(chunk1, is_last=False)
        assert len(evts1) == 1
        assert evts1[0].event_type == TranscriptEventType.ERROR
        assert evts1[0].error is not None
        assert evts1[0].error.code == "SIMULATED_TRANSCRIBER_ERROR"
        assert orchestrator.accumulator.last_error is not None
        assert orchestrator.accumulator.last_error.code == "SIMULATED_TRANSCRIBER_ERROR"

        # Clean recovery: reset the orchestrator and accumulator
        orchestrator.reset()
        assert orchestrator.accumulator.final_count == 0
        assert orchestrator.accumulator.last_error is None

        # Verify fresh transcription works cleanly post-recovery
        fresh_chunk = create_deterministic_chunk(sequence_id=2, timestamp=1.0, duration_ms=20.0)
        fresh_adapter = DeterministicFakeTranscriber(script=["System recovered successfully."])
        orchestrator._adapter = fresh_adapter
        fresh_adapter.initialize(session_id=session_id)

        fresh_events = orchestrator.process_chunk(fresh_chunk, is_last=True)
        assert len(fresh_events) > 0
        assert "System" in orchestrator.get_transcript(include_interim=False) or "recovered" in orchestrator.get_transcript(include_interim=False)
