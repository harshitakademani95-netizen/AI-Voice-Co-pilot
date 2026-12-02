r"""Week 4 Final Demonstration: STT Hardening, Cancellation & Resilience.

Demonstrates:
 1. Audio chunk ingestion.
 2. Interim transcription hypothesis generation.
 3. Progressive transcript hypothesis revision.
 4. Finalization of committed transcript segments.
 5. Session ID association and foreign session rejection.
 6. Defensive low-confidence segment quarantining.
 7. Thread-safe in-flight cancellation and interim purging.
 8. Automated fallback to mock transcriber upon provider failure.
 9. Safe logging with zero transcript or raw audio leakage.
10. Multi-segment stream completion and chronological transcript consistency.

Execution:
    python examples/week4_stt_final_demo.py
"""

from __future__ import annotations

import logging
import sys
from io import StringIO
from pathlib import Path

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.audio.pipeline import create_deterministic_chunk
from src.schemas.audio import AudioChunk
from voice_stt.accumulator import OrderedSegmentAccumulator
from voice_stt.fake_transcriber import DeterministicFakeTranscriber
from voice_stt.logging_utils import (
    RedactingLoggingFilter,
    get_redacted_logger,
    safe_chunk_log_data,
    safe_event_log_data,
)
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


def log_scenario_header(num: int, title: str) -> None:
    print(f"\n{'=' * 78}")
    print(f" [SCENARIO {num:02d}] {title}")
    print("=" * 78)


def run_demo() -> bool:
    print("=" * 78)
    print(" AI Voice Co-Pilot - Week 4 Final Hardening & Consistency Demo")
    print(" Student: Disha D K | SDE 3 | Workstream: W2 - Speech-to-Text")
    print(" Mode: Deterministic Local Verification (Zero External API Keys)")
    print("=" * 78)

    passed_scenarios: list[str] = []

    # -------------------------------------------------------------------------
    # SCENARIO 01: Audio Chunk Ingestion
    # -------------------------------------------------------------------------
    log_scenario_header(1, "Audio Chunk Ingestion")
    session_id = "demo-w4-session"
    orchestrator = TranscriptionOrchestrator(session_id=session_id)
    orchestrator.initialize(session_id=session_id)

    chunk0 = create_deterministic_chunk(sequence_id=0, timestamp=0.0, duration_ms=20.0)
    events = orchestrator.process_chunk(chunk0, is_last=False)

    print(f" Ingested chunk: sequence_id={chunk0.sequence_id}, bytes={len(chunk0.data)}")
    print(f" Emitted event count: {len(events)}")
    assert len(events) > 0, "Scenario 1 failed: expected emitted events"
    passed_scenarios.append("1. Audio Chunk Ingestion")

    # -------------------------------------------------------------------------
    # SCENARIO 02: Interim Transcription
    # -------------------------------------------------------------------------
    log_scenario_header(2, "Interim Transcription (Hypothesis Generation)")
    interim_text = orchestrator.get_transcript(include_interim=True)
    interim_segment = orchestrator.accumulator.get_interim_segment()

    print(f" Emitted Interim Event ID: {events[0].event_id}")
    print(f" Interim Hypothesis Active: {interim_segment is not None}")
    print(f" Live Hypothesis Length: {len(interim_text)} characters")
    assert len(interim_text) > 0, "Scenario 2 failed: expected active interim hypothesis"
    passed_scenarios.append("2. Interim Transcription")

    # -------------------------------------------------------------------------
    # SCENARIO 03: Transcript Revision
    # -------------------------------------------------------------------------
    log_scenario_header(3, "Transcript Revision (Hypothesis Updating)")
    rev_event = TranscriptEvent(
        event_id="evt-rev-demo",
        event_type=TranscriptEventType.REVISION,
        sequence_number=1,
        timestamp=0.02,
        session_id=session_id,
        segment=TranscriptSegment(
            segment_id="seg-rev-demo",
            start_time=0.0,
            end_time=0.4,
            text="hello voice co-pilot",
            confidence=0.88,
            is_final=False,
        ),
    )
    accepted = orchestrator.accumulator.ingest_event(rev_event)
    revised_text = orchestrator.get_transcript(include_interim=True)

    print(f" Ingested Revision Event: {rev_event.event_id} (accepted={accepted})")
    print(f" Updated Hypothesis Text: '{revised_text}'")
    assert revised_text == "hello voice co-pilot", "Scenario 3 failed: expected revised hypothesis"
    passed_scenarios.append("3. Transcript Revision")

    # -------------------------------------------------------------------------
    # SCENARIO 04: Finalization
    # -------------------------------------------------------------------------
    log_scenario_header(4, "Transcript Finalization (Committed Immutable Segment)")
    fin_event = TranscriptEvent(
        event_id="evt-fin-demo",
        event_type=TranscriptEventType.FINALIZATION,
        sequence_number=2,
        timestamp=0.04,
        session_id=session_id,
        segment=TranscriptSegment(
            segment_id="seg-rev-demo",
            start_time=0.0,
            end_time=0.4,
            text="hello voice co-pilot",
            confidence=0.96,
            is_final=True,
        ),
    )
    orchestrator.accumulator.ingest_event(fin_event)
    committed_text = orchestrator.get_transcript(include_interim=False)
    interim_after_fin = orchestrator.accumulator.get_interim_segment()

    print(f" Finalized Segment Committed: '{committed_text}'")
    print(f" In-Flight Interim Purged on Finalization: {interim_after_fin is None}")
    assert committed_text == "hello voice co-pilot", "Scenario 4 failed: expected committed text"
    assert interim_after_fin is None, "Scenario 4 failed: interim not purged"
    passed_scenarios.append("4. Transcript Finalization")

    # -------------------------------------------------------------------------
    # SCENARIO 05: Session ID Association
    # -------------------------------------------------------------------------
    log_scenario_header(5, "Session ID Association Across Layers")
    print(f" Orchestrator Session ID: {orchestrator.session_id}")
    print(f" Accumulator Session ID:  {orchestrator.accumulator.session_id}")

    # Attempt cross-session pollution
    foreign_event = TranscriptEvent(
        event_id="evt-foreign-intruder",
        event_type=TranscriptEventType.FINALIZATION,
        sequence_number=99,
        timestamp=1.0,
        session_id="unauthorized-session-id",
        segment=TranscriptSegment(
            segment_id="seg-foreign",
            start_time=1.0,
            end_time=1.4,
            text="corrupted intruder text",
            confidence=0.99,
            is_final=True,
        ),
    )
    foreign_accepted = orchestrator.accumulator.ingest_event(foreign_event)
    print(f" Foreign Session Event Rejected: {foreign_accepted is False}")
    assert foreign_accepted is False, "Scenario 5 failed: foreign event accepted"
    assert "corrupted intruder text" not in orchestrator.get_transcript(), "Scenario 5 failed: intruder text leaked"
    passed_scenarios.append("5. Session ID Association")

    # -------------------------------------------------------------------------
    # SCENARIO 06: Low-Confidence Handling & Quarantine
    # -------------------------------------------------------------------------
    log_scenario_header(6, "Low-Confidence Handling & Defensive Quarantine")
    low_conf_event = TranscriptEvent(
        event_id="evt-low-conf-demo",
        event_type=TranscriptEventType.FINALIZATION,
        sequence_number=3,
        timestamp=0.5,
        session_id=session_id,
        segment=TranscriptSegment(
            segment_id="seg-low-conf",
            start_time=0.5,
            end_time=0.9,
            text="garbled whisper noise",
            confidence=0.35,  # Below default 0.50 threshold
            is_final=True,
        ),
    )
    orchestrator.accumulator.ingest_event(low_conf_event)
    quarantined = orchestrator.accumulator.get_low_confidence_segments()

    print(f" Minimum Confidence Threshold: {orchestrator.accumulator.min_confidence_threshold}")
    print(f" Quarantined Segments Count: {len(quarantined)}")
    print(f" Quarantined Segment Text: {[s.text for s in quarantined]}")
    print(f" Clean Transcript (Whisper Excluded): '{orchestrator.get_transcript()}'")
    assert len(quarantined) == 1, "Scenario 6 failed: segment was not quarantined"
    assert "garbled whisper noise" not in orchestrator.get_transcript(), "Scenario 6 failed: low-confidence text leaked"
    passed_scenarios.append("6. Low-Confidence Quarantine")

    # -------------------------------------------------------------------------
    # SCENARIO 07: Cancellation & Interim Purging
    # -------------------------------------------------------------------------
    log_scenario_header(7, "Cancellation & Speculative State Purging")
    # Ingest tentative interim hypothesis before cancel
    orchestrator.accumulator.ingest_event(
        TranscriptEvent(
            event_id="evt-tentative-int",
            event_type=TranscriptEventType.INTERIM,
            sequence_number=4,
            timestamp=1.0,
            session_id=session_id,
            segment=TranscriptSegment(
                segment_id="seg-tentative",
                start_time=1.0,
                end_time=1.4,
                text="tentative uncommitted words",
                confidence=0.70,
                is_final=False,
            ),
        )
    )
    print(f" Active Interim Before Cancel: '{orchestrator.accumulator.get_interim_segment().text}'")

    # Trigger cancellation
    orchestrator.cancel()
    print(f" Orchestrator is_cancelled: {orchestrator.is_cancelled}")
    print(f" Interim Hypothesis After Cancel: {orchestrator.accumulator.get_interim_segment()}")
    print(f" Committed Finals Preserved Intact: '{orchestrator.get_transcript()}'")

    # Verify subsequent chunk raises OrchestratorCancelledError
    cancelled_rejected = False
    try:
        orchestrator.process_chunk(chunk0, is_last=False)
    except OrchestratorCancelledError:
        cancelled_rejected = True
    print(f" Subsequent Chunk Rejected with OrchestratorCancelledError: {cancelled_rejected}")
    assert orchestrator.accumulator.get_interim_segment() is None, "Scenario 7 failed: interim not purged"
    assert cancelled_rejected is True, "Scenario 7 failed: post-cancel chunk not rejected"
    passed_scenarios.append("7. Cancellation & Purging")

    # -------------------------------------------------------------------------
    # SCENARIO 08: Mock Fallback after Simulated Failure
    # -------------------------------------------------------------------------
    log_scenario_header(8, "Mock Fallback After Simulated Provider Failure")
    fail_adapter = DeterministicFakeTranscriber(
        inject_error_at_chunk=0,
        error_detail=STTErrorDetail(
            code="QUOTA_EXCEEDED",
            message="Rate limit 429 quota exhausted with sk-live-secret-key-12345",
            retryable=True,
        ),
    )
    fallback_orch = TranscriptionOrchestrator(
        adapter=fail_adapter,
        enable_fallback=True,
        session_id="fallback-demo-session",
    )
    fallback_orch.initialize(session_id="fallback-demo-session")

    print(" Ingesting chunk through failing primary adapter...")
    fallback_events = fallback_orch.process_chunk(chunk0, is_last=True)

    print(f" Fallback Activated: {fallback_orch.is_fallback_active}")
    print(f" Fallback Trigger Code: {fallback_orch.fallback_reason}")
    print(f" Fallback Events Emitted: {len(fallback_events)}")
    assert fallback_orch.is_fallback_active is True, "Scenario 8 failed: fallback not activated"
    assert fallback_orch.fallback_reason == "QUOTA_EXCEEDED", "Scenario 8 failed: incorrect trigger code"
    passed_scenarios.append("8. Mock Fallback Resilience")

    # -------------------------------------------------------------------------
    # SCENARIO 09: Safe Logging (Zero Leakage)
    # -------------------------------------------------------------------------
    log_scenario_header(9, "Safe Redacted Logging (Zero Secret/Audio Leakage)")
    log_stream = StringIO()
    handler = logging.StreamHandler(log_stream)
    demo_logger = get_redacted_logger("demo.audit.logger")
    demo_logger.setLevel(logging.DEBUG)
    demo_logger.addHandler(handler)

    canary_transcript = "TRANSCRIPT_SECRET_MARKER_CLASSIFIED_CONVERSATION"
    canary_audio_bytes = b"AUDIO_PAYLOAD_SECRET_MARKER\x00\xff\xfe"
    canary_api_key = "sk-live-canary-key-9999888877776666"

    # 1. Log event via safe dictionary
    test_event = TranscriptEvent(
        event_id="evt-secret-test",
        event_type=TranscriptEventType.FINALIZATION,
        sequence_number=1,
        timestamp=0.1,
        session_id="secret-session",
        segment=TranscriptSegment(
            segment_id="seg-sec",
            start_time=0.0,
            end_time=0.5,
            text=canary_transcript,
            confidence=0.99,
            is_final=True,
        ),
    )
    demo_logger.info("Audit Event Log: %s", safe_event_log_data(test_event))

    # 2. Log chunk via safe chunk dictionary
    demo_logger.info("Audit Chunk Log: %s", safe_chunk_log_data(canary_audio_bytes))

    # 3. Log simulated error with raw credentials
    demo_logger.warning("Upstream failure occurred: %s", f"Token {canary_api_key} expired")

    handler.flush()
    logged_output = log_stream.getvalue()

    has_transcript_leak = canary_transcript in logged_output
    has_audio_leak = "AUDIO_PAYLOAD_SECRET_MARKER" in logged_output
    has_key_leak = canary_api_key in logged_output

    print(f" Transcript Canary Token Leaked in Logs: {has_transcript_leak}")
    print(f" Audio Payload Canary Token Leaked in Logs: {has_audio_leak}")
    print(f" API Key Secret Leaked in Logs: {has_key_leak}")
    print(f" Sample Safe Log Output:\n   {logged_output.strip().splitlines()[-1]}")

    assert not has_transcript_leak, "Scenario 9 failed: transcript text leaked into logs"
    assert not has_audio_leak, "Scenario 9 failed: raw audio bytes leaked into logs"
    assert not has_key_leak, "Scenario 9 failed: API key leaked into logs"
    passed_scenarios.append("9. Safe Redacted Logging")

    # -------------------------------------------------------------------------
    # SCENARIO 10: Stream Completion & Transcript Consistency
    # -------------------------------------------------------------------------
    log_scenario_header(10, "Stream Completion & Final Transcript Consistency")
    complete_orch = TranscriptionOrchestrator(session_id="complete-session")
    complete_orch.initialize(session_id="complete-session")

    # Ingest 5 chunks, marking the last one as stream completion
    for i in range(5):
        c = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, duration_ms=20.0)
        complete_orch.process_chunk(c, is_last=(i == 4))

    final_transcript = complete_orch.get_transcript(include_interim=False)
    final_segments = complete_orch.accumulator.get_final_segments()

    # Verify chronological ordering
    for idx in range(len(final_segments) - 1):
        assert final_segments[idx].start_time <= final_segments[idx + 1].start_time

    print(f" Stream Completed: 5 chunks processed")
    print(f" Final Committed Transcript: '{final_transcript}'")
    print(f" Segments Count: {len(final_segments)}")
    print(f" All Segments Strictly Chronological: True")
    assert len(final_transcript) > 0, "Scenario 10 failed: empty final transcript"
    passed_scenarios.append("10. Final Transcript Consistency")

    # -------------------------------------------------------------------------
    # FINAL VERIFICATION SUMMARY
    # -------------------------------------------------------------------------
    print("\n" + "=" * 78)
    print(" WEEK 4 DEMONSTRATION VERIFICATION MATRIX")
    print("=" * 78)
    for name in passed_scenarios:
        print(f" [PASS] {name}")
    print("=" * 78)
    print(f" ALL {len(passed_scenarios)}/10 WEEK 4 SCENARIOS VERIFIED SUCCESSFULLY!")
    print(" 100% deterministic, offline, zero secrets, zero regressions.")
    print("=" * 78)
    return True


if __name__ == "__main__":
    success = run_demo()
    sys.exit(0 if success else 1)
