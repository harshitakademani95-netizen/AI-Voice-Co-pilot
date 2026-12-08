"""
Reusable Deterministic Regression Fixtures for Audio & VAD (Week 4, D28-D29).

Provides standardized, hardware-free synthetic fixtures across 12 canonical test scenarios:
1. Normal audio input (clean speech chunks)
2. Long-duration audio (multi-segment continuous stream)
3. Silence (pure zero-amplitude baseline)
4. Noise bursts (transient energy spikes rejected by VAD debounce)
5. Sequence gaps (anomalous sequence gaps triggering buffer gap metrics)
6. Duplicate chunks (duplicated sequence IDs rejected by buffer)
7. Device disconnect (disconnect mid-stream)
8. Successful reconnection (clean restoration of capture)
9. Failed reconnection (persistent hardware fault)
10. No device available (empty device catalog)
11. Permission denied (microphone access blocked)
12. Cancellation during capture (idempotent resource purge)
"""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

from src.audio.device import (
    AudioDeviceInfo,
    AudioDeviceInterface,
    AudioPermissionState,
    MockAudioDevice,
)
from src.audio.pipeline import AudioPipeline, create_deterministic_chunk
from src.schemas.audio import AudioChunk, AudioError, AudioFormat


class FaultyMockDevice(MockAudioDevice):
    """Device adapter for simulating persistent initialization or reconnection errors."""

    def __init__(self, fail_on_open: bool = False, fail_on_reconnect: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.fail_on_open = fail_on_open
        self.fail_on_reconnect = fail_on_reconnect

    def open(self) -> None:
        if self.fail_on_open:
            raise AudioError(message="Hardware initialization failed (I/O error)", code="DEVICE_INIT_FAILED")
        super().open()

    def reconnect(self, device_id: Optional[str] = None) -> bool:
        if self.fail_on_reconnect:
            raise AudioError(message="Hardware fault during reconnect", code="DEVICE_RECONNECT_FAILED")
        return super().reconnect(device_id)


def create_normal_audio_fixture(
    chunk_count: int = 20,
    amplitude: float = 0.5,
    sample_rate: int = 16000,
) -> List[AudioChunk]:
    """Generates a sequence of clean, valid speech audio chunks."""
    chunks = []
    for i in range(chunk_count):
        chunks.append(
            create_deterministic_chunk(
                sequence_id=i,
                timestamp=i * 0.02,
                amplitude=amplitude,
                sample_rate=sample_rate,
            )
        )
    return chunks


def create_long_duration_audio_fixture(
    chunk_count: int = 500,
    cycle_size: int = 25,
    sample_rate: int = 16000,
) -> List[AudioChunk]:
    """Generates an extended audio stream alternating between speech and silence."""
    chunks = []
    for i in range(chunk_count):
        is_speech = ((i // cycle_size) % 2 == 0)
        chunks.append(
            create_deterministic_chunk(
                sequence_id=i,
                timestamp=i * 0.02,
                amplitude=0.5 if is_speech else 0.0,
                sample_rate=sample_rate,
            )
        )
    return chunks


def create_silence_fixture(
    chunk_count: int = 20,
    sample_rate: int = 16000,
) -> List[AudioChunk]:
    """Generates continuous zero-amplitude silence audio chunks."""
    chunks = []
    for i in range(chunk_count):
        chunks.append(
            create_deterministic_chunk(
                sequence_id=i,
                timestamp=i * 0.02,
                amplitude=0.0,
                sample_rate=sample_rate,
            )
        )
    return chunks


def create_noise_burst_fixture(
    pre_silence_chunks: int = 5,
    burst_chunks: int = 1,
    post_silence_chunks: int = 5,
    burst_amplitude: float = 0.8,
) -> List[AudioChunk]:
    """Generates a transient high-energy noise burst shorter than min_speech_duration_ms."""
    chunks = []
    seq = 0
    # Pre-silence
    for _ in range(pre_silence_chunks):
        chunks.append(create_deterministic_chunk(sequence_id=seq, timestamp=seq * 0.02, amplitude=0.0))
        seq += 1
    # Noise burst (20 ms)
    for _ in range(burst_chunks):
        chunks.append(create_deterministic_chunk(sequence_id=seq, timestamp=seq * 0.02, amplitude=burst_amplitude))
        seq += 1
    # Post-silence
    for _ in range(post_silence_chunks):
        chunks.append(create_deterministic_chunk(sequence_id=seq, timestamp=seq * 0.02, amplitude=0.0))
        seq += 1
    return chunks


def create_sequence_gap_fixture(gap_size: int = 5) -> List[AudioChunk]:
    """Generates chunks with an anomalous sequence ID skip (e.g., 0, 1, 2, then jumps past gap)."""
    chunks = [
        create_deterministic_chunk(sequence_id=0, timestamp=0.00, amplitude=0.4),
        create_deterministic_chunk(sequence_id=1, timestamp=0.02, amplitude=0.4),
        create_deterministic_chunk(sequence_id=2, timestamp=0.04, amplitude=0.4),
        create_deterministic_chunk(sequence_id=2 + gap_size + 1, timestamp=(2 + gap_size + 1) * 0.02, amplitude=0.4),
        create_deterministic_chunk(sequence_id=2 + gap_size + 2, timestamp=(2 + gap_size + 2) * 0.02, amplitude=0.4),
    ]
    return chunks


def create_duplicate_chunk_fixture() -> Tuple[AudioChunk, AudioChunk]:
    """Generates two chunks sharing identical sequence_id to test duplicate rejection."""
    chk1 = create_deterministic_chunk(sequence_id=10, timestamp=0.20, amplitude=0.5)
    chk2 = create_deterministic_chunk(sequence_id=10, timestamp=0.20, amplitude=0.5)
    return chk1, chk2


def create_device_disconnect_fixture() -> MockAudioDevice:
    """Creates a MockAudioDevice pre-initialized with GRANTED permission, ready to disconnect."""
    dev = MockAudioDevice(initial_permission=AudioPermissionState.GRANTED)
    dev.open()
    return dev


def create_successful_reconnection_fixture() -> Tuple[MockAudioDevice, str]:
    """Creates a MockAudioDevice configured for clean disconnection and subsequent reconnection."""
    dev = MockAudioDevice(initial_permission=AudioPermissionState.GRANTED)
    target_device_id = dev.selected_device.device_id if dev.selected_device else "mock-mic-default"
    return dev, target_device_id


def create_failed_reconnection_fixture() -> FaultyMockDevice:
    """Creates a FaultyMockDevice that will fail persistently on reconnect attempts."""
    return FaultyMockDevice(fail_on_reconnect=True, initial_permission=AudioPermissionState.GRANTED)


def create_no_device_available_fixture() -> MockAudioDevice:
    """Creates an empty MockAudioDevice with zero available devices."""
    return MockAudioDevice(devices=[])


def create_permission_denied_fixture() -> MockAudioDevice:
    """Creates a MockAudioDevice with permission state explicitly DENIED."""
    return MockAudioDevice(initial_permission=AudioPermissionState.DENIED)


def create_cancellation_fixture(session_id: str = "reg-cancel-sess") -> AudioPipeline:
    """Creates a running AudioPipeline ready for cancellation and resource purge testing."""
    dev = MockAudioDevice(initial_permission=AudioPermissionState.GRANTED)
    pipe = AudioPipeline(device=dev, session_id=session_id)
    pipe.start()
    return pipe


def create_speech_transitions_fixture(
    cycles: int = 2,
    chunks_per_phase: int = 5,
    sample_rate: int = 16000,
) -> List[AudioChunk]:
    """Generates clean alternating silence -> speech -> silence cycles to test VAD transitions."""
    chunks: List[AudioChunk] = []
    seq = 0
    for _ in range(cycles):
        for _ in range(chunks_per_phase):
            chunks.append(create_deterministic_chunk(sequence_id=seq, timestamp=seq * 0.02, amplitude=0.0, sample_rate=sample_rate))
            seq += 1
        for _ in range(chunks_per_phase):
            chunks.append(create_deterministic_chunk(sequence_id=seq, timestamp=seq * 0.02, amplitude=0.55, sample_rate=sample_rate))
            seq += 1
    for _ in range(chunks_per_phase):
        chunks.append(create_deterministic_chunk(sequence_id=seq, timestamp=seq * 0.02, amplitude=0.0, sample_rate=sample_rate))
        seq += 1
    return chunks


def create_buffer_overflow_fixture(
    capacity: int = 5,
    burst_count: int = 15,
    session_id: str = "reg-overflow-sess",
) -> Tuple[AudioPipeline, List[AudioChunk]]:
    """Creates a small-capacity AudioPipeline and burst of chunks exceeding buffer capacity."""
    dev = MockAudioDevice(initial_permission=AudioPermissionState.GRANTED)
    pipe = AudioPipeline(device=dev, buffer_capacity=capacity, session_id=session_id)
    pipe.start()
    burst = [
        create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, amplitude=0.45)
        for i in range(burst_count)
    ]
    return pipe, burst
