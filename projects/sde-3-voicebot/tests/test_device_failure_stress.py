"""
Device Failure and Recovery Stress Test Suite (Week 4, D25-D27).

Evaluates the 10 canonical device failure and recovery stress scenarios:
1. Device disconnects during active capture.
2. Device reconnects successfully.
3. Repeated disconnect and reconnect cycles (5-10 continuous cycles).
4. No audio device is available.
5. Device permission is denied.
6. Device initialization fails.
7. Device reconnect fails repeatedly.
8. Device disappears during a long session.
9. Session is cancelled during device failure.
10. A cancelled session attempts to reconnect.

Acceptance:
- No application crashes or uncaught exceptions.
- No leaked buffers or active resources.
- Indicator never displays RECORDING during failure.
- No duplicate device events emitted.
- Cancelled sessions are never revived.
- Clear and useful standardized AudioError codes.
"""

import unittest
from typing import List

from src.audio.device import (
    AudioDeviceInfo,
    AudioDeviceInterface,
    AudioPermissionState,
    MockAudioDevice,
)
from src.audio.lifecycle import AudioCaptureIndicatorState, AudioLifecycleState
from src.audio.pipeline import AudioPipeline, create_deterministic_chunk
from src.schemas.audio import AudioError, AudioEventType


class FailingMockAudioDevice(MockAudioDevice):
    """Mock device capable of simulating initialization failures and persistent reconnect errors."""

    def __init__(self, fail_on_open: bool = False, fail_on_reconnect: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.fail_on_open = fail_on_open
        self.fail_on_reconnect = fail_on_reconnect

    def open(self) -> None:
        if self.fail_on_open:
            raise AudioError(message="Hardware initialization failed (I/O error)", code="DEVICE_INIT_FAILED")
        super().open()

    def reconnect(self, device_id: str | None = None) -> bool:
        if self.fail_on_reconnect:
            raise AudioError(message="Persistent hardware fault on reconnect", code="DEVICE_RECONNECT_FAILED")
        return super().reconnect(device_id)


class TestDeviceFailureStress(unittest.TestCase):
    """Test suite covering the 10 canonical device failure stress scenarios."""

    def test_scenario_01_device_disconnects_during_active_capture(self):
        """1. Device disconnects during active capture: transitions safely to ERROR and closes segment."""
        pipe = AudioPipeline(session_id="scen-01-sess")
        pipe.start()
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.RECORDING)

        # Process a speech chunk to open a speech segment
        chk = create_deterministic_chunk(sequence_id=0, timestamp=0.0, amplitude=0.5)
        pipe.process_chunk(chk)

        # Disconnect device
        pipe.device.disconnect()
        loss_evt = pipe.handle_device_loss()

        self.assertEqual(pipe.state, AudioLifecycleState.ERROR)
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)
        self.assertEqual(loss_evt.event_type, AudioEventType.DEVICE_LOST)
        self.assertIsNone(pipe.active_segment_id, "Active segment was not closed upon device loss")

    def test_scenario_02_device_reconnects_successfully(self):
        """2. Device reconnects successfully: capture resumes and DEVICE_RECONNECTED event emitted."""
        pipe = AudioPipeline(session_id="scen-02-sess")
        pipe.start()
        pipe.device.disconnect()
        pipe.handle_device_loss()
        self.assertEqual(pipe.state, AudioLifecycleState.ERROR)

        # Reconnect
        reconnected = pipe.reconnect_device(resume_capture=True)
        self.assertTrue(reconnected)
        self.assertEqual(pipe.state, AudioLifecycleState.RUNNING)
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.RECORDING)

        recon_evts = pipe.get_events_by_type(AudioEventType.DEVICE_RECONNECTED)
        self.assertEqual(len(recon_evts), 1)
        pipe.stop()

    def test_scenario_03_repeated_disconnect_and_reconnect_cycles(self):
        """3. Repeated disconnect and reconnect cycles (8 continuous cycles without leakage or corruption)."""
        pipe = AudioPipeline(session_id="scen-03-sess")
        pipe.start()

        for cycle in range(8):
            # Capture speech chunk
            chk = create_deterministic_chunk(sequence_id=cycle * 2, timestamp=cycle * 0.04, amplitude=0.5)
            pipe.process_chunk(chk)

            # Disconnect
            pipe.device.disconnect()
            pipe.handle_device_loss()
            self.assertEqual(pipe.state, AudioLifecycleState.ERROR)
            self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)

            # Reconnect
            success = pipe.reconnect_device(resume_capture=True)
            self.assertTrue(success)
            self.assertEqual(pipe.state, AudioLifecycleState.RUNNING)
            self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.RECORDING)

        loss_evts = pipe.get_events_by_type(AudioEventType.DEVICE_LOST)
        recon_evts = pipe.get_events_by_type(AudioEventType.DEVICE_RECONNECTED)
        self.assertEqual(len(loss_evts), 8)
        self.assertEqual(len(recon_evts), 8)
        pipe.stop()

    def test_scenario_04_no_audio_device_available(self):
        """4. No audio device is available: attempting to start raises clear AudioError."""
        empty_device = MockAudioDevice(devices=[])
        pipe = AudioPipeline(device=empty_device, session_id="scen-04-sess")

        with self.assertRaises(AudioError) as ctx:
            pipe.start()
        self.assertIn(ctx.exception.code, ["NO_DEVICE_SELECTED", "NO_DEVICE_AVAILABLE"])
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_scenario_05_device_permission_denied(self):
        """5. Device permission is denied: start() fails with PERMISSION_DENIED; indicator remains STOPPED."""
        device = MockAudioDevice(initial_permission=AudioPermissionState.DENIED)
        pipe = AudioPipeline(device=device, session_id="scen-05-sess")

        with self.assertRaises(AudioError) as ctx:
            pipe.start()
        self.assertEqual(ctx.exception.code, "PERMISSION_DENIED")
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_scenario_06_device_initialization_fails(self):
        """6. Device initialization fails: device open raises error; pipeline safely enters ERROR state."""
        faulty_device = FailingMockAudioDevice(fail_on_open=True, initial_permission=AudioPermissionState.GRANTED)
        pipe = AudioPipeline(device=faulty_device, session_id="scen-06-sess")

        with self.assertRaises(AudioError) as ctx:
            pipe.start()
        self.assertEqual(ctx.exception.code, "DEVICE_INIT_FAILED")
        self.assertEqual(pipe.state, AudioLifecycleState.ERROR)
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_scenario_07_device_reconnect_fails_repeatedly(self):
        """7. Device reconnect fails repeatedly: pipeline remains safely in ERROR without looping or crashing."""
        faulty_device = FailingMockAudioDevice(fail_on_reconnect=True, initial_permission=AudioPermissionState.GRANTED)
        pipe = AudioPipeline(device=faulty_device, session_id="scen-07-sess")
        pipe.start()

        pipe.handle_device_loss()
        self.assertEqual(pipe.state, AudioLifecycleState.ERROR)

        # Attempt reconnect 5 times in a row
        for _ in range(5):
            success = pipe.reconnect_device(resume_capture=True)
            self.assertFalse(success)
            self.assertEqual(pipe.state, AudioLifecycleState.ERROR)
            self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)

        # No false reconnected events emitted
        self.assertEqual(len(pipe.get_events_by_type(AudioEventType.DEVICE_RECONNECTED)), 0)

    def test_scenario_08_device_disappears_during_long_session(self):
        """8. Device disappears during a long session (at chunk 1,000): handles gracefully and flushes buffer."""
        pipe = AudioPipeline(buffer_capacity=30, max_event_history=100, session_id="scen-08-sess")
        pipe.start()

        for i in range(1000):
            chk = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, amplitude=0.4 if i % 2 == 0 else 0.0)
            pipe.process_chunk(chk)

        # Sudden device failure
        pipe.device.disconnect()
        pipe.handle_device_loss()

        self.assertEqual(pipe.state, AudioLifecycleState.ERROR)
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)
        # Attempting process_step while in ERROR safely returns None without crashing
        self.assertIsNone(pipe.process_step())
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_scenario_09_session_cancelled_during_device_failure(self):
        """9. Session is cancelled during device failure: cancel() succeeds, purges buffers, sets CANCELLED."""
        pipe = AudioPipeline(session_id="scen-09-sess")
        pipe.start()
        pipe.handle_device_loss()
        self.assertEqual(pipe.state, AudioLifecycleState.ERROR)

        # Cancel while in ERROR state
        cancel_evt = pipe.cancel(reason="abort_during_error")
        self.assertEqual(cancel_evt.event_type, AudioEventType.CANCELLED)
        self.assertEqual(pipe.state, AudioLifecycleState.STOPPED)
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)
        self.assertTrue(pipe.is_cancelled)

    def test_scenario_10_cancelled_session_blocks_reconnect(self):
        """10. A cancelled session attempts to reconnect: blocked completely, returns False, never revives."""
        pipe = AudioPipeline(session_id="scen-10-sess")
        pipe.start()
        pipe.cancel(reason="explicit_cancellation")
        self.assertTrue(pipe.is_cancelled)

        # Attempt to reconnect on cancelled session
        reconnect_res = pipe.reconnect_device(resume_capture=True)
        self.assertFalse(reconnect_res, "Reconnection must be rejected on a cancelled session")
        self.assertEqual(pipe.state, AudioLifecycleState.STOPPED)
        self.assertEqual(pipe.capture_state, AudioCaptureIndicatorState.STOPPED)
        self.assertEqual(len(pipe.get_events_by_type(AudioEventType.DEVICE_RECONNECTED)), 0)


if __name__ == "__main__":
    unittest.main()
