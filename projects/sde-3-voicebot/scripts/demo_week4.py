#!/usr/bin/env python3
"""
Week 4 Audio & VAD Hardening Demonstration Script (Days 22–30).

Workstream: W1 - Audio & VAD Hardening
Author: Harshita G Kademani | SDE 3 | Academia AI Voice Bot

Demonstrates both:
1. Normal Scenario (10 steps):
   - Session initialization with deterministic mock device
   - Synthetic audio capture start and capture indicator transition to RECORDING
   - Speech detection through VAD across deterministic speech & silence chunks
   - SPEECH_START and SPEECH_END event emissions with valid segment IDs
   - Audio processing through VAD & bounded buffer
   - Speech segment handoff to STT bridge & verified mock transcript output
   - Session stop, capture indicator transition to STOPPED, and buffer/resource cleanup
2. Failure Scenario (9 steps):
   - Start audio session and begin synthetic audio processing
   - Simulate device disconnection mid-stream
   - Display DEVICE_LOST event and update capture indicator to STOPPED / ERROR
   - Attempt device reconnection -> demonstrate successful recovery
   - Demonstrate graceful reconnection rejection on cancelled session
   - Verify sequence integrity & resource cleanup (buffer empty, resources released)

Outputs clean structured JSON lines for automated verification and telemetry.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

# Ensure project root is on sys.path
_current_dir = Path(__file__).resolve().parent
_project_dir = _current_dir.parent
_src_dir = _project_dir / "src"
for p in [str(_src_dir), str(_project_dir)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from src.audio.backend_integration import AudioBackendSessionManager
from src.audio.device import AudioPermissionState, MockAudioDevice
from src.audio.lifecycle import AudioCaptureIndicatorState, AudioLifecycleState
from src.audio.pipeline import (
    AudioPipeline,
    create_deterministic_chunk,
    generate_speech_fixture,
)
from src.audio.transcription_integration import AudioTranscriptionBridge
from src.audio.vad import VADConfig
from src.repositories.session_repository import session_repository
from src.schemas.audio import AudioError, AudioEventType, AudioFormat
from src.voice_stt.accumulator import OrderedSegmentAccumulator
from src.voice_stt.fake_transcriber import DeterministicFakeTranscriber


def emit_json(phase: str, status: str, payload: Dict[str, Any]) -> None:
    """Emit a structured JSON log line with ISO timestamp."""
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "phase": phase,
        "status": status,
        **payload,
    }
    print(json.dumps(record, default=str))


def run_week4_demonstration() -> int:
    """Execute complete Week 4 Normal and Failure demonstration scenarios."""
    # Silence expected pipeline warning print noise to keep JSONL output clean
    logging.getLogger("src.audio.pipeline").setLevel(logging.ERROR)

    emit_json(
        "INITIALIZATION",
        "INFO",
        {
            "event": "STARTING_WEEK_4_HARDENING_DEMO",
            "workstream": "W1 - Audio & VAD Hardening",
            "author": "Harshita G Kademani (SDE 3)",
            "version": "Week 4 (Days 22-30)",
        },
    )

    fmt = AudioFormat(sample_rate=16000, channels=1, sample_width=2)
    vad_config = VADConfig(
        energy_threshold=0.015,
        speech_probability_threshold=0.4,
        min_speech_duration_ms=40.0,
        min_silence_duration_ms=60.0,
    )

    backend = AudioBackendSessionManager(repository=session_repository)

    # =========================================================================
    # SCENARIO 1: NORMAL END-TO-END AUDIO & VAD CAPTURE LIFECYCLE
    # =========================================================================
    emit_json("NORMAL_SCENARIO", "START", {"scenario": "Normal Capture, VAD, STT Handoff, and Cleanup"})
    session_id_norm = f"w4-demo-norm-{int(time.time())}"
    correlation_id_norm = f"corr-{session_id_norm}"

    session_repository.create(session_id=session_id_norm, metadata={"correlation_id": correlation_id_norm})
    emit_json(
        "NORMAL_SCENARIO",
        "SESSION_INITIALIZED",
        {"session_id": session_id_norm, "backend_state": "CREATED"},
    )

    # 1. Start audio capture -> indicator RECORDING
    dev_norm = MockAudioDevice(audio_format=fmt, initial_permission=AudioPermissionState.GRANTED)
    pipe_norm = AudioPipeline(
        device=dev_norm,
        vad_config=vad_config,
        session_id=session_id_norm,
        correlation_id=correlation_id_norm,
        max_event_history=100,
    )
    backend._active_pipelines[session_id_norm] = pipe_norm
    pipe_norm.start()

    capture_state_started = backend.get_capture_state(session_id_norm)
    assert capture_state_started == AudioCaptureIndicatorState.RECORDING, (
        f"Expected RECORDING, got {capture_state_started}"
    )

    emit_json(
        "NORMAL_SCENARIO",
        "CAPTURE_STARTED",
        {
            "session_id": session_id_norm,
            "lifecycle_state": pipe_norm.lifecycle.state.value,
            "capture_indicator": capture_state_started.value,
            "assertion": "INDICATOR_IS_RECORDING",
        },
    )

    # 2. Stream deterministic speech chunks, then silence chunks through VAD
    speech_chunks = generate_speech_fixture(num_chunks=5, amplitude=0.55)
    silence_chunks = [
        create_deterministic_chunk(sequence_id=5 + i, timestamp=0.1 + i * 0.02, amplitude=0.0)
        for i in range(5)
    ]

    for ch in speech_chunks:
        pipe_norm.process_chunk_direct(ch)
    for ch in silence_chunks:
        pipe_norm.process_chunk_direct(ch)

    events_norm = pipe_norm.get_events()
    speech_start_events = [e for e in events_norm if e.event_type == AudioEventType.SPEECH_START]
    speech_end_events = [e for e in events_norm if e.event_type == AudioEventType.SPEECH_END]

    assert len(speech_start_events) >= 1, "Expected SPEECH_START event"
    assert len(speech_end_events) >= 1, "Expected SPEECH_END event"
    first_seg_id = speech_start_events[0].segment_id
    assert first_seg_id is not None and len(first_seg_id) > 0, "Expected non-null segment_id"

    emit_json(
        "NORMAL_SCENARIO",
        "VAD_EVENTS_EMITTED",
        {
            "speech_start_count": len(speech_start_events),
            "speech_end_count": len(speech_end_events),
            "first_segment_id": first_seg_id,
            "assertion": "SPEECH_START_AND_END_VERIFIED",
        },
    )

    # 3. Speech segment handoff to STT bridge
    stt_bridge = AudioTranscriptionBridge(
        pipeline=pipe_norm,
        transcriber=DeterministicFakeTranscriber(script=["I need help with my course schedule"], seed=42),
        accumulator=OrderedSegmentAccumulator(),
        session_id=session_id_norm,
        correlation_id=correlation_id_norm,
    )
    backend._active_bridges[session_id_norm] = stt_bridge

    for evt in events_norm:
        stt_bridge.feed_audio_event(evt)

    transcript = stt_bridge.get_full_transcript()
    confidence = stt_bridge.accumulator.get_average_confidence()
    assert len(transcript) > 0, "Expected non-empty mock transcript"

    emit_json(
        "NORMAL_SCENARIO",
        "STT_HANDOFF_COMPLETED",
        {
            "transcript": transcript,
            "confidence": confidence,
            "assertion": "TRANSCRIPT_VERIFIED",
        },
    )

    # 4. Stop capture and verify indicator & complete resource cleanup
    backend.stop_audio_capture(session_id_norm)
    backend.cleanup_session(session_id_norm, force=True)
    capture_state_stopped = backend.get_capture_state(session_id_norm)
    assert capture_state_stopped == AudioCaptureIndicatorState.STOPPED
    assert pipe_norm.buffer.is_empty

    emit_json(
        "NORMAL_SCENARIO",
        "CAPTURE_STOPPED",
        {
            "session_id": session_id_norm,
            "capture_indicator": capture_state_stopped.value,
            "buffer_size": pipe_norm.buffer.current_size,
            "resources_cleaned": session_id_norm not in backend._active_pipelines,
            "assertion": "INDICATOR_STOPPED_AND_RESOURCES_CLEANED",
        },
    )

    # =========================================================================
    # SCENARIO 2: HARDWARE FAILURE, RECOVERY, SEQUENCE INTEGRITY & CANCELLATION
    # =========================================================================
    emit_json("FAILURE_SCENARIO", "START", {"scenario": "Device Loss, Reconnect, Sequence Integrity, and Cancelled Guard"})
    session_id_fail = f"w4-demo-fail-{int(time.time())}"
    correlation_id_fail = f"corr-{session_id_fail}"

    session_repository.create(session_id=session_id_fail, metadata={"correlation_id": correlation_id_fail})
    dev_fail = MockAudioDevice(audio_format=fmt, initial_permission=AudioPermissionState.GRANTED)
    pipe_fail = AudioPipeline(
        device=dev_fail,
        vad_config=vad_config,
        session_id=session_id_fail,
        correlation_id=correlation_id_fail,
        max_event_history=100,
    )
    backend._active_pipelines[session_id_fail] = pipe_fail

    # 1. Start capture and stream initial chunks
    pipe_fail.start()
    pipe_fail.process_chunk_direct(create_deterministic_chunk(sequence_id=0, timestamp=0.0, amplitude=0.5))
    pipe_fail.process_chunk_direct(create_deterministic_chunk(sequence_id=1, timestamp=0.02, amplitude=0.5))

    # 2. Simulate device loss mid-stream
    dev_fail.disconnect("USB Audio Interface Disconnected unexpectedly")
    err_loss = AudioError("USB Audio Interface Disconnected unexpectedly", code="DEVICE_DISCONNECTED")
    pipe_fail.handle_device_loss(err_loss)
    capture_state_after_loss = backend.get_capture_state(session_id_fail)
    device_lost_events = [e for e in pipe_fail.get_events() if e.event_type == AudioEventType.DEVICE_LOST]

    assert len(device_lost_events) >= 1, "Expected DEVICE_LOST event"
    assert capture_state_after_loss == AudioCaptureIndicatorState.STOPPED
    assert pipe_fail.state == AudioLifecycleState.ERROR

    emit_json(
        "FAILURE_SCENARIO",
        "DEVICE_LOSS_SIMULATED",
        {
            "device_lost_events": len(device_lost_events),
            "lifecycle_state": pipe_fail.state.value,
            "capture_indicator": capture_state_after_loss.value,
            "error_detail": pipe_fail.last_error.message if pipe_fail.last_error else None,
            "assertion": "DEVICE_LOST_EMITTED_AND_INDICATOR_STOPPED",
        },
    )

    # 3. Successful recovery on valid reconnect & verify sequence integrity
    reconnect_ok = pipe_fail.reconnect_device("mock-mic-headset", resume_capture=True)
    assert reconnect_ok is True, "Device reconnection failed"
    pipe_fail.process_chunk_direct(create_deterministic_chunk(sequence_id=2, timestamp=0.04, amplitude=0.5))

    all_evts = pipe_fail.get_events()
    seq_numbers = [e.sequence_number for e in all_evts]
    assert seq_numbers == sorted(seq_numbers) and len(set(seq_numbers)) == len(seq_numbers), (
        f"Event sequence integrity failed: {seq_numbers}"
    )

    emit_json(
        "FAILURE_SCENARIO",
        "RECONNECT_RECOVERY_SUCCESS",
        {
            "reconnect_status": reconnect_ok,
            "active_device_id": pipe_fail.device.selected_device.device_id if pipe_fail.device.selected_device else "mock-mic-headset",
            "resumed_capture_state": pipe_fail.capture_state.value,
            "event_sequence_monotonic": True,
            "total_events_ordered": len(seq_numbers),
            "assertion": "RECONNECT_RECOVERY_AND_SEQUENCE_INTEGRITY_VERIFIED",
        },
    )

    # 4. Graceful rejection on cancelled session + complete cleanup
    pipe_fail.cancel(reason="demo_failure_abort")
    assert pipe_fail.is_cancelled is True

    rejected_reconnect = pipe_fail.reconnect_device("mock-mic-headset", resume_capture=True)
    assert rejected_reconnect is False, "Reconnect should have been rejected for cancelled pipeline"
    backend.cleanup_session(session_id_fail, force=True)
    assert pipe_fail.buffer.is_empty

    emit_json(
        "FAILURE_SCENARIO",
        "CANCELLED_RECONNECT_REJECTED",
        {
            "is_cancelled": pipe_fail.is_cancelled,
            "reconnect_result": rejected_reconnect,
            "final_capture_indicator": backend.get_capture_state(session_id_fail).value,
            "final_buffer_size": pipe_fail.buffer.current_size,
            "resources_cleaned": session_id_fail not in backend._active_pipelines,
            "assertion": "ZOMBIE_RECONNECT_REJECTED_AND_RESOURCES_CLEANED",
        },
    )

    emit_json(
        "FINAL_SUMMARY",
        "SUCCESS",
        {
            "verdict": "WEEK_4_HARDENING_DEMONSTRATION_COMPLETE",
            "normal_scenario": "PASSED",
            "failure_scenario": "PASSED",
            "author": "Harshita G Kademani (SDE 3)",
        },
    )
    return 0


if __name__ == "__main__":
    sys.exit(run_week4_demonstration())
