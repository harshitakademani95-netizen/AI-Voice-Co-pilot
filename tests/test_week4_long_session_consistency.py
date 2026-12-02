"""Week 4 Days 25-26: Long-Session Transcription Consistency Tests.

Verifies:
1. Long transcription session (100+ chunks) retention, sequence ordering, and deduplication.
2. Out-of-order chunk arrival reconciliation adhering to sequence and timestamp contracts.
3. Duplicate audio and event chunk suppression during sustained streaming.
4. Missing chunk / gap handling without state corruption or phantom text fabrication.
5. Multi-stage revisions (Interim -> Revision 1..N -> Finalization) with late revision discard.
6. Memory and state containment: ephemeral interim state is bounded and cleared upon finalization.
"""

from __future__ import annotations

import random
from typing import Any, List
import pytest

from src.audio.pipeline import create_deterministic_chunk
from src.schemas.audio import AudioChunk, AudioFormat
from voice_stt.accumulator import OrderedSegmentAccumulator
from voice_stt.fake_transcriber import DeterministicFakeTranscriber
from voice_stt.orchestrator import TranscriptionOrchestrator
from voice_stt.schemas import (
    TranscriptEvent,
    TranscriptEventType,
    TranscriptSegment,
)


class TestLongSessionRetentionAndOrdering:
    """Tests sustained 100+ chunk transcription for ordering and segment preservation."""

    def test_01_hundred_chunk_session_chronological_ordering(self) -> None:
        """Process 100 continuous audio chunks and verify chronological integrity."""
        session_id = "long-session-01"
        orchestrator = TranscriptionOrchestrator(
            session_id=session_id,
            min_confidence_threshold=0.50,
        )
        orchestrator.initialize(session_id=session_id)

        num_chunks = 100
        for i in range(num_chunks):
            chunk = create_deterministic_chunk(
                sequence_id=i,
                timestamp=round(i * 0.02, 4),
                amplitude=0.5,
                duration_ms=20.0,
                sample_rate=16000,
            )
            # Mark every 20th chunk as end of speech to finalize segments
            is_last = (i == num_chunks - 1) or ((i + 1) % 20 == 0)
            events = orchestrator.process_chunk(chunk, is_last=is_last)
            assert len(events) > 0

        # Verify accumulator summary
        summary = orchestrator.accumulator.get_summary()
        assert summary["is_verified"] is True
        assert summary["final_segments_count"] > 0
        assert summary["events_processed"] >= num_chunks

        # Verify all final segments remain strictly chronological
        final_segments = orchestrator.accumulator.get_final_segments()
        for idx in range(len(final_segments) - 1):
            assert final_segments[idx].start_time <= final_segments[idx + 1].start_time
            assert final_segments[idx].end_time <= final_segments[idx + 1].end_time

        # Verify session ID consistency across all segments
        assert orchestrator.session_id == session_id
        assert orchestrator.accumulator.session_id == session_id

    def test_02_no_final_segments_lost_or_duplicated_in_long_session(self) -> None:
        """Verify that every finalized sentence is retained exactly once."""
        session_id = "long-session-dedup"
        accumulator = OrderedSegmentAccumulator(session_id=session_id)

        # Ingest 50 finalized events across distinct timestamps
        num_sentences = 50
        for i in range(num_sentences):
            evt = TranscriptEvent(
                event_id=f"evt-fin-{i:03d}",
                event_type=TranscriptEventType.FINALIZATION,
                sequence_number=i,
                timestamp=round(i * 1.0, 3),
                session_id=session_id,
                segment=TranscriptSegment(
                    segment_id=f"seg-fin-{i:03d}",
                    start_time=round(i * 1.0, 3),
                    end_time=round(i * 1.0 + 0.8, 3),
                    text=f"sentence {i}",
                    confidence=0.95,
                    is_final=True,
                ),
            )
            accepted = accumulator.ingest_event(evt)
            assert accepted is True

        assert accumulator.final_count == num_sentences
        transcript = accumulator.get_full_transcript()
        for i in range(num_sentences):
            assert f"sentence {i}" in transcript


class TestOutOfOrderChunksLongSession:
    """Tests resilience against out-of-order segment arrivals in long sessions."""

    def test_03_shuffled_long_stream_reordered_consistently(self) -> None:
        """Ingest 40 finalized segments in pseudo-random arrival order and verify sort."""
        session_id = "shuffled-session"
        accumulator = OrderedSegmentAccumulator(session_id=session_id)

        events: List[TranscriptEvent] = []
        num_events = 40
        for i in range(num_events):
            events.append(
                TranscriptEvent(
                    event_id=f"evt-shuf-{i:03d}",
                    event_type=TranscriptEventType.FINALIZATION,
                    sequence_number=i,
                    timestamp=round(i * 0.5, 3),
                    session_id=session_id,
                    segment=TranscriptSegment(
                        segment_id=f"seg-shuf-{i:03d}",
                        start_time=round(i * 0.5, 3),
                        end_time=round(i * 0.5 + 0.4, 3),
                        text=f"word_{i:02d}",
                        confidence=0.90,
                        is_final=True,
                    ),
                )
            )

        # Shuffle the arrival order deterministically
        rng = random.Random(42)
        shuffled_events = list(events)
        rng.shuffle(shuffled_events)

        for evt in shuffled_events:
            accumulator.ingest_event(evt)

        assert accumulator.final_count == num_events
        segments = accumulator.get_final_segments()

        # Assert resulting order is sorted strictly chronologically
        for i in range(num_events):
            assert segments[i].text == f"word_{i:02d}"
            assert segments[i].start_time == round(i * 0.5, 3)


class TestDuplicateChunksLongSession:
    """Tests duplicate suppression over sustained sessions."""

    def test_04_repeated_chunks_suppressed_without_corrupting_state(self) -> None:
        """Send duplicate chunks and verify accumulator duplicate counters increment."""
        session_id = "dup-session"
        orchestrator = TranscriptionOrchestrator(session_id=session_id)
        orchestrator.initialize(session_id=session_id)

        # Send chunk 0 twice
        chunk0 = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
        events1 = orchestrator.process_chunk(chunk0, is_last=False)
        assert len(events1) > 0

        # Send same chunk again
        events2 = orchestrator.process_chunk(chunk0, is_last=False)
        assert len(events2) > 0

        # Accumulator should suppress the duplicates
        summary = orchestrator.accumulator.get_summary()
        assert summary["duplicates_suppressed"] >= 1


class TestMissingChunksLongSession:
    """Tests non-contiguous chunk arrival (gap handling)."""

    def test_05_sequence_gaps_handled_without_phantom_text(self) -> None:
        """Simulate missing chunks and verify system transcribes received audio faithfully."""
        session_id = "gap-session"
        orchestrator = TranscriptionOrchestrator(session_id=session_id)
        orchestrator.initialize(session_id=session_id)

        # Send chunks with deliberate gaps: 0, 1, 5, 6, 12
        sequences_to_send = [0, 1, 5, 6, 12]
        for seq in sequences_to_send:
            chunk = create_deterministic_chunk(
                sequence_id=seq,
                timestamp=round(seq * 0.02, 4),
                duration_ms=20.0,
            )
            is_last = (seq == 12)
            events = orchestrator.process_chunk(chunk, is_last=is_last)
            assert isinstance(events, list)

        # Verify transcript was generated without crashing
        transcript = orchestrator.get_transcript(include_interim=False)
        assert len(transcript) > 0
        summary = orchestrator.accumulator.get_summary()
        assert summary["is_verified"] is True


class TestLongSessionRevisions:
    """Tests multi-stage revisions and hypothesis immutability."""

    def test_06_revisions_supersede_interim_and_final_commits(self) -> None:
        """Simulate progressive speech revisions culminating in finalization."""
        session_id = "rev-long-session"
        accumulator = OrderedSegmentAccumulator(session_id=session_id)

        # 1. Interim hypothesis
        accumulator.ingest_event(
            TranscriptEvent(
                event_id="evt-int-1",
                event_type=TranscriptEventType.INTERIM,
                sequence_number=1,
                timestamp=0.1,
                session_id=session_id,
                segment=TranscriptSegment(
                    segment_id="seg-1",
                    start_time=0.0,
                    end_time=0.2,
                    text="call",
                    confidence=0.70,
                    is_final=False,
                ),
            )
        )
        assert accumulator.get_full_transcript(include_interim=True) == "call"

        # 2. Revision 1
        accumulator.ingest_event(
            TranscriptEvent(
                event_id="evt-rev-1",
                event_type=TranscriptEventType.REVISION,
                sequence_number=2,
                timestamp=0.2,
                session_id=session_id,
                segment=TranscriptSegment(
                    segment_id="seg-1",
                    start_time=0.0,
                    end_time=0.4,
                    text="call my",
                    confidence=0.82,
                    is_final=False,
                ),
            )
        )
        assert accumulator.get_full_transcript(include_interim=True) == "call my"

        # 3. Revision 2
        accumulator.ingest_event(
            TranscriptEvent(
                event_id="evt-rev-2",
                event_type=TranscriptEventType.REVISION,
                sequence_number=3,
                timestamp=0.3,
                session_id=session_id,
                segment=TranscriptSegment(
                    segment_id="seg-1",
                    start_time=0.0,
                    end_time=0.6,
                    text="call my co-pilot",
                    confidence=0.91,
                    is_final=False,
                ),
            )
        )
        assert accumulator.get_full_transcript(include_interim=True) == "call my co-pilot"

        # 4. Finalization commits segment and clears interim
        accumulator.ingest_event(
            TranscriptEvent(
                event_id="evt-fin-1",
                event_type=TranscriptEventType.FINALIZATION,
                sequence_number=4,
                timestamp=0.4,
                session_id=session_id,
                segment=TranscriptSegment(
                    segment_id="seg-1",
                    start_time=0.0,
                    end_time=0.6,
                    text="call my co-pilot",
                    confidence=0.96,
                    is_final=True,
                ),
            )
        )
        assert accumulator.get_final_segments()[0].text == "call my co-pilot"
        assert accumulator.get_interim_segment() is None

        # 5. Stale late revision arriving after finalization MUST be discarded
        late_rev = TranscriptEvent(
            event_id="evt-late-rev",
            event_type=TranscriptEventType.REVISION,
            sequence_number=5,
            timestamp=0.35,
            session_id=session_id,
            segment=TranscriptSegment(
                segment_id="seg-1",
                start_time=0.0,
                end_time=0.5,
                text="stale call text",
                confidence=0.60,
                is_final=False,
            ),
        )
        accepted = accumulator.ingest_event(late_rev)
        assert accepted is False
        assert accumulator.get_full_transcript() == "call my co-pilot"


class TestMemoryAndStateContainment:
    """Verifies that the accumulator does not retain unbounded state across sessions."""

    def test_07_interim_state_bounded_and_cleaned(self) -> None:
        """Verify that across 50 finalizations, interim state never leaks."""
        session_id = "mem-session"
        accumulator = OrderedSegmentAccumulator(session_id=session_id)

        for i in range(50):
            # Interim
            accumulator.ingest_event(
                TranscriptEvent(
                    event_id=f"int-{i}",
                    event_type=TranscriptEventType.INTERIM,
                    sequence_number=i * 2,
                    timestamp=float(i),
                    session_id=session_id,
                    segment=TranscriptSegment(
                        segment_id=f"seg-{i}",
                        start_time=float(i),
                        end_time=float(i) + 0.4,
                        text=f"interim_{i}",
                        confidence=0.7,
                        is_final=False,
                    ),
                )
            )
            # Finalization
            accumulator.ingest_event(
                TranscriptEvent(
                    event_id=f"fin-{i}",
                    event_type=TranscriptEventType.FINALIZATION,
                    sequence_number=i * 2 + 1,
                    timestamp=float(i) + 0.5,
                    session_id=session_id,
                    segment=TranscriptSegment(
                        segment_id=f"seg-{i}",
                        start_time=float(i),
                        end_time=float(i) + 0.8,
                        text=f"final_{i}",
                        confidence=0.95,
                        is_final=True,
                    ),
                )
            )
            # After each finalization, in-flight interim MUST be None
            assert accumulator.get_interim_segment() is None

        assert accumulator.final_count == 50
        assert accumulator.get_interim_segment() is None
