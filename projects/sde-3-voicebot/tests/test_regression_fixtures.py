"""
Automated Unit Tests for Reusable Regression Fixtures (Week 4, D28-D29).

Verifies the integrity and contracts of all 12 regression fixtures:
- Normal audio, long-duration, silence, noise bursts, gaps, duplicates
- Device disconnect, successful reconnect, failed reconnect, no device, denied permission, cancellation
"""

import unittest

from src.audio.device import AudioPermissionState
from src.audio.fixtures import (
    create_buffer_overflow_fixture,
    create_cancellation_fixture,
    create_device_disconnect_fixture,
    create_duplicate_chunk_fixture,
    create_failed_reconnection_fixture,
    create_long_duration_audio_fixture,
    create_no_device_available_fixture,
    create_noise_burst_fixture,
    create_normal_audio_fixture,
    create_permission_denied_fixture,
    create_sequence_gap_fixture,
    create_silence_fixture,
    create_speech_transitions_fixture,
    create_successful_reconnection_fixture,
)
from src.audio.lifecycle import AudioCaptureIndicatorState, AudioLifecycleState
from src.audio.pipeline import AudioPipeline
from src.schemas.audio import AudioChunk, AudioError, AudioEventType


class TestRegressionFixtures(unittest.TestCase):
    """Verifies that each regression fixture behaves according to its specifications."""

    def test_fixture_01_normal_audio(self):
        chunks = create_normal_audio_fixture(chunk_count=10)
        self.assertEqual(len(chunks), 10)
        for i, c in enumerate(chunks):
            self.assertEqual(c.sequence_id, i)
            self.assertGreater(len(c.data), 0)

    def test_fixture_02_long_duration_audio(self):
        chunks = create_long_duration_audio_fixture(chunk_count=100, cycle_size=10)
        self.assertEqual(len(chunks), 100)
        self.assertEqual(chunks[0].sequence_id, 0)
        self.assertEqual(chunks[-1].sequence_id, 99)

    def test_fixture_03_silence(self):
        chunks = create_silence_fixture(chunk_count=5)
        self.assertEqual(len(chunks), 5)
        for c in chunks:
            # Check all zero bytes
            self.assertTrue(all(b == 0 for b in c.data))

    def test_fixture_04_noise_burst(self):
        chunks = create_noise_burst_fixture(pre_silence_chunks=3, burst_chunks=1, post_silence_chunks=3)
        self.assertEqual(len(chunks), 7)
        pipe = AudioPipeline()
        pipe.start()
        # Feed through pipeline, noise burst must not trigger speech start
        speech_starts = []
        for c in chunks:
            evts = pipe.process_chunk(c)
            for e in evts:
                if e.event_type == AudioEventType.SPEECH_START:
                    speech_starts.append(e)
        pipe.stop()
        self.assertEqual(len(speech_starts), 0, "Transient noise burst falsely triggered speech onset")

    def test_fixture_05_sequence_gap(self):
        chunks = create_sequence_gap_fixture(gap_size=10)
        pipe = AudioPipeline()
        pipe.start()
        for c in chunks:
            pipe.buffer.push(c)
        pipe.stop()
        metrics = pipe.buffer.get_metrics()
        self.assertGreaterEqual(metrics.sequence_gap_events, 1)

    def test_fixture_06_duplicate_chunks(self):
        chk1, chk2 = create_duplicate_chunk_fixture()
        self.assertEqual(chk1.sequence_id, chk2.sequence_id)
        pipe = AudioPipeline()
        pipe.start()
        res1 = pipe.buffer.push(chk1)
        res2 = pipe.buffer.push(chk2)
        pipe.stop()
        self.assertEqual(res1.status.value, "ACCEPTED")
        self.assertEqual(res2.status.value, "REJECTED_DUPLICATE")

    def test_fixture_07_device_disconnect(self):
        dev = create_device_disconnect_fixture()
        self.assertTrue(dev.is_connected)
        self.assertTrue(dev.is_open)
        dev.disconnect()
        self.assertFalse(dev.is_connected)
        self.assertFalse(dev.is_open)

    def test_fixture_08_successful_reconnection(self):
        dev, dev_id = create_successful_reconnection_fixture()
        dev.open()
        dev.disconnect()
        self.assertFalse(dev.is_connected)
        rec = dev.reconnect(dev_id)
        self.assertTrue(rec)
        self.assertTrue(dev.is_connected)

    def test_fixture_09_failed_reconnection(self):
        dev = create_failed_reconnection_fixture()
        with self.assertRaises(AudioError):
            dev.reconnect()

    def test_fixture_10_no_device_available(self):
        dev = create_no_device_available_fixture()
        self.assertEqual(len(dev.list_devices()), 0)
        pipe = AudioPipeline(device=dev)
        with self.assertRaises(AudioError):
            pipe.start()

    def test_fixture_11_permission_denied(self):
        dev = create_permission_denied_fixture()
        self.assertEqual(dev.get_permission_status(), AudioPermissionState.DENIED)
        pipe = AudioPipeline(device=dev)
        with self.assertRaises(AudioError) as ctx:
            pipe.start()
        self.assertEqual(ctx.exception.code, "PERMISSION_DENIED")

    def test_fixture_12_cancellation_during_capture(self):
        pipe = create_cancellation_fixture("test-cancel-fixture")
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.RECORDING)
        cancel_evt = pipe.cancel(reason="test_fixture")
        self.assertEqual(cancel_evt.event_type, AudioEventType.CANCELLED)
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)
        self.assertTrue(pipe.is_cancelled)

    def test_fixture_13_speech_transitions(self):
        chunks = create_speech_transitions_fixture(cycles=2, chunks_per_phase=5)
        pipe = AudioPipeline(session_id="test-trans-fixture")
        pipe.start()
        starts, ends = [], []
        for chk in chunks:
            for e in pipe.process_chunk(chk):
                if e.event_type == AudioEventType.SPEECH_START:
                    starts.append(e)
                elif e.event_type == AudioEventType.SPEECH_END:
                    ends.append(e)
        pipe.stop()
        self.assertEqual(len(starts), 2)
        self.assertEqual(len(ends), 2)

    def test_fixture_14_buffer_overflow(self):
        pipe, burst = create_buffer_overflow_fixture(capacity=5, burst_count=15)
        for chk in burst:
            pipe.buffer.push(chk)
        metrics = pipe.buffer.get_metrics()
        self.assertEqual(pipe.buffer.current_size, 5)
        self.assertEqual(metrics.total_dropped, 10)
        pipe.stop()
        self.assertEqual(pipe.buffer.current_size, 0)


if __name__ == "__main__":
    unittest.main()
