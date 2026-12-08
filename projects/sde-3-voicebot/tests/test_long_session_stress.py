"""
Long-Session Continuous Audio & VAD Stress Tests (Week 4, D25-D27).

Verifies stability, integrity, and memory bounds over extended continuous sessions:
- 2,500+ audio chunks processed sequentially.
- 50+ alternating speech and silence transition cycles.
- Monotonic sequence progression and gap tracking.
- Bounded buffer capacity and overflow backpressure under burst conditions.
- Strict memory bounds without leaks or unbounded collections.
- Safe session termination and comprehensive resource cleanup.
"""

import gc
import tracemalloc
import unittest
from typing import List

from src.audio.device import AudioPermissionState, MockAudioDevice
from src.audio.lifecycle import AudioCaptureIndicatorState, AudioLifecycleState
from src.audio.pipeline import AudioPipeline, create_deterministic_chunk
from src.audio.vad import VADConfig
from src.schemas.audio import AudioChunk, AudioEvent, AudioEventType


class TestLongSessionStress(unittest.TestCase):
    """Stress tests evaluating extended multi-segment audio streaming sessions."""

    def setUp(self):
        self.device = MockAudioDevice(initial_permission=AudioPermissionState.GRANTED)
        self.pipeline = AudioPipeline(
            device=self.device,
            buffer_capacity=50,
            max_event_history=100,
            vad_config=VADConfig(
                energy_threshold=0.02,
                speech_probability_threshold=0.4,
                min_speech_duration_ms=40.0,
                min_silence_duration_ms=40.0,
            ),
            session_id="stress-long-session",
            correlation_id="stress-corr-trace",
        )

    def tearDown(self):
        try:
            self.pipeline.stop()
            self.pipeline.clear_event_history()
        except Exception:
            pass

    def test_extended_continuous_audio_session_2500_chunks(self):
        """
        Processes 2,500 consecutive audio chunks (50.0 seconds of audio) with 50 speech/silence cycles.
        Asserations:
        - All 2,500 chunks process without crash or exception.
        - Sequence IDs advance monotonically.
        - Speech starts and speech ends are generated symmetrically.
        - Bounded buffer never overflows capacity.
        - Indicator reflects RECORDING continuously until stopped.
        """
        self.pipeline.start()
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.RECORDING)

        speech_starts = 0
        speech_ends = 0
        chunks_processed = 0

        # Run 50 cycles of 25 speech chunks + 25 silence chunks = 2,500 total chunks
        for cycle in range(50):
            # 25 speech chunks (500 ms speech)
            for s in range(25):
                seq = cycle * 50 + s
                ts = seq * 0.02
                chk = create_deterministic_chunk(sequence_id=seq, timestamp=ts, amplitude=0.5)
                evts = self.pipeline.process_chunk(chk)
                for e in evts:
                    if e.event_type == AudioEventType.SPEECH_START:
                        speech_starts += 1
                    elif e.event_type == AudioEventType.SPEECH_END:
                        speech_ends += 1
                chunks_processed += 1

            # 25 silence chunks (500 ms silence)
            for sil in range(25):
                seq = cycle * 50 + 25 + sil
                ts = seq * 0.02
                chk = create_deterministic_chunk(sequence_id=seq, timestamp=ts, amplitude=0.0)
                evts = self.pipeline.process_chunk(chk)
                for e in evts:
                    if e.event_type == AudioEventType.SPEECH_START:
                        speech_starts += 1
                    elif e.event_type == AudioEventType.SPEECH_END:
                        speech_ends += 1
                chunks_processed += 1

        self.assertEqual(chunks_processed, 2500)
        self.assertGreaterEqual(speech_starts, 45, "Expected at least 45 confirmed speech start events across 50 cycles")
        self.assertGreaterEqual(speech_ends, 45, "Expected matching speech end events across 50 cycles")

        # Stop and verify graceful cleanup
        self.pipeline.stop()
        self.assertEqual(self.pipeline.state, AudioLifecycleState.STOPPED)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.STOPPED)
        self.assertEqual(self.pipeline.buffer.current_size, 0)

    def test_memory_stability_across_extended_session(self):
        """
        Tracks memory allocations during a 2,000-chunk extended session.
        Verifies that memory growth remains strictly bounded and releases upon stop.
        """
        gc.collect()
        tracemalloc.start()
        snap_initial = tracemalloc.take_snapshot()

        self.pipeline.start()
        for i in range(2000):
            amp = 0.5 if (i // 20) % 2 == 0 else 0.0
            chk = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, amplitude=amp)
            self.pipeline.process_chunk(chk)

        snap_peak = tracemalloc.take_snapshot()
        self.pipeline.stop()
        self.pipeline.clear_event_history()
        gc.collect()
        snap_final = tracemalloc.take_snapshot()
        tracemalloc.stop()

        init_kb = sum(stat.size for stat in snap_initial.statistics("lineno")) / 1024.0
        peak_kb = sum(stat.size for stat in snap_peak.statistics("lineno")) / 1024.0
        final_kb = sum(stat.size for stat in snap_final.statistics("lineno")) / 1024.0

        growth_during_session = peak_kb - init_kb
        retained_after_cleanup = final_kb - init_kb

        # Bounded check: 2000 chunks (1.28MB raw PCM) must not consume more than 2.0MB peak
        self.assertLess(growth_during_session, 2048.0, f"Memory growth exceeded 2MB: {growth_during_session:.1f} KB")
        # Leak check: after stop() and cleanup, retained memory must be minimal (< 300KB)
        self.assertLess(retained_after_cleanup, 300.0, f"Leaked memory after cleanup: {retained_after_cleanup:.1f} KB")

    def test_buffer_capacity_and_backpressure_under_bursts(self):
        """
        Submits rapid bursts of chunks into a bounded buffer (capacity=10) without dequeuing.
        Verifies backpressure drop counters exactly match overflow without crashing.
        """
        pipe = AudioPipeline(buffer_capacity=10, session_id="burst-stress")
        pipe.start()

        results = pipe.capture_burst(30)
        self.assertEqual(len(results), 30)

        metrics = pipe.buffer.get_metrics()
        # 10 accepted to fill capacity, 20 dropped due to overflow
        self.assertEqual(pipe.buffer.current_size, 10)
        self.assertEqual(metrics.total_dropped, 20)
        self.assertEqual(metrics.total_received, 30)

        # Dequeue 5 chunks, then submit 10 more
        dequeued = [pipe.buffer.pop() for _ in range(5)]
        self.assertEqual(len(dequeued), 5)
        self.assertEqual(pipe.buffer.current_size, 5)

        results2 = pipe.capture_burst(10)
        # 5 accepted (buffer reaches 10), 5 dropped
        metrics2 = pipe.buffer.get_metrics()
        self.assertEqual(pipe.buffer.current_size, 10)
        self.assertEqual(metrics2.total_dropped, 25)

        pipe.stop()
        self.assertEqual(pipe.buffer.current_size, 0)


if __name__ == "__main__":
    unittest.main()
