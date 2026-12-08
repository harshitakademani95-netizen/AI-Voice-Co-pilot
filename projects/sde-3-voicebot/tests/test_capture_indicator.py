"""
Automated Unit and Route Tests for Audio Capture Indicator (Week 4, D22-D24).

Verifies:
- Start transitions indicator state to RECORDING
- Pause transitions indicator state to PAUSED
- Resume transitions indicator state to RECORDING
- Stop transitions indicator state to STOPPED
- Cancel transitions indicator state to STOPPED
- Device loss transitions lifecycle to ERROR and indicator to STOPPED with error metadata
- Reconnection updates indicator accurately upon capture resume
- Indicator never displays RECORDING when capture is inactive
- REST API endpoint GET /sessions/{id}/audio/capture-state and control routes operate coherently
"""

import unittest
from typing import Any, Coroutine

from src.audio.backend_integration import audio_backend_manager
from src.audio.device import AudioPermissionState, MockAudioDevice
from src.audio.lifecycle import AudioCaptureIndicatorState, AudioLifecycleController, AudioLifecycleState
from src.audio.pipeline import AudioPipeline
from src.models.session import SessionCreateRequest, SessionState
from src.repositories.session_repository import session_repository
from src.routes.sessions import (
    cancel_session_audio,
    create_session,
    get_session_audio_capture_state,
    init_session_audio,
    pause_session_audio_capture,
    resume_session_audio_capture,
    stop_session_audio_capture,
)


def run_sync(coro: Coroutine[Any, Any, Any]) -> Any:
    """Execute coroutine synchronously without spawning background threads."""
    try:
        coro.send(None)
    except StopIteration as exc:
        return exc.value
    raise RuntimeError("Coroutine did not complete synchronously")


class TestCaptureIndicator(unittest.TestCase):
    """Test suite for high-level AudioCaptureIndicatorState and lifecycle transitions."""

    def setUp(self):
        self.device = MockAudioDevice(initial_permission=AudioPermissionState.GRANTED)
        self.controller = AudioLifecycleController(device=self.device)
        self.pipeline = AudioPipeline(device=self.device, session_id="test-indicator-sess")

    def tearDown(self):
        try:
            self.pipeline.stop()
        except Exception:
            pass

    def test_initial_state_is_stopped(self):
        """Indicator must start in STOPPED state while lifecycle is IDLE."""
        self.assertEqual(self.controller.state, AudioLifecycleState.IDLE)
        self.assertEqual(self.controller.capture_state, AudioCaptureIndicatorState.STOPPED)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_start_transitions_to_recording(self):
        """Starting audio capture transitions indicator to RECORDING."""
        self.pipeline.start()
        self.assertEqual(self.pipeline.state, AudioLifecycleState.RUNNING)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.RECORDING)

    def test_pause_transitions_to_paused(self):
        """Pausing active audio capture transitions indicator to PAUSED."""
        self.pipeline.start()
        self.pipeline.pause()
        self.assertEqual(self.pipeline.state, AudioLifecycleState.PAUSED)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.PAUSED)

    def test_resume_transitions_to_recording(self):
        """Resuming paused audio capture transitions indicator back to RECORDING."""
        self.pipeline.start()
        self.pipeline.pause()
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.PAUSED)

        self.pipeline.resume()
        self.assertEqual(self.pipeline.state, AudioLifecycleState.RUNNING)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.RECORDING)

    def test_stop_transitions_to_stopped(self):
        """Stopping active audio capture transitions indicator to STOPPED."""
        self.pipeline.start()
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.RECORDING)

        self.pipeline.stop()
        self.assertEqual(self.pipeline.state, AudioLifecycleState.STOPPED)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_cancel_transitions_to_stopped(self):
        """Cancelling active audio capture transitions indicator to STOPPED."""
        self.pipeline.start()
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.RECORDING)

        self.pipeline.cancel(reason="user_cancelled")
        self.assertTrue(self.pipeline.is_cancelled)
        self.assertEqual(self.pipeline.state, AudioLifecycleState.STOPPED)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_device_failure_and_reconnection_transitions(self):
        """Device loss reports STOPPED/ERROR; valid reconnection updates state accurately."""
        self.pipeline.start()
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.RECORDING)

        self.device.disconnect("Simulated USB disconnect")
        self.pipeline.handle_device_loss()
        self.assertEqual(self.pipeline.state, AudioLifecycleState.ERROR)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.STOPPED)

        # Reconnect with resume_capture=True -> returns to RECORDING
        ok = self.pipeline.reconnect_device(resume_capture=True)
        self.assertTrue(ok)
        self.assertEqual(self.pipeline.state, AudioLifecycleState.RUNNING)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.RECORDING)

    def test_reconnection_without_resume_stays_stopped(self):
        """Reconnecting with resume_capture=False restores device readiness while keeping indicator STOPPED."""
        self.pipeline.start()
        self.device.disconnect("Simulated disconnect")
        self.pipeline.handle_device_loss()

        ok = self.pipeline.reconnect_device(resume_capture=False)
        self.assertTrue(ok)
        self.assertEqual(self.pipeline.capture_state, AudioCaptureIndicatorState.STOPPED)

    def test_indicator_never_displays_recording_when_inactive(self):
        """Invariant check: indicator only displays RECORDING in RUNNING state."""
        for state in [
            AudioLifecycleState.IDLE,
            AudioLifecycleState.STARTING,
            AudioLifecycleState.PAUSED,
            AudioLifecycleState.STOPPING,
            AudioLifecycleState.STOPPED,
            AudioLifecycleState.ERROR,
        ]:
            self.controller._state = state
            if state == AudioLifecycleState.PAUSED:
                self.assertEqual(self.controller.capture_state, AudioCaptureIndicatorState.PAUSED)
            else:
                self.assertEqual(self.controller.capture_state, AudioCaptureIndicatorState.STOPPED)
            self.assertNotEqual(self.controller.capture_state, AudioCaptureIndicatorState.RECORDING)


class TestCaptureIndicatorRoutes(unittest.TestCase):
    """Test suite verifying capture state API endpoints including device loss, cancel, and reconnect."""

    def setUp(self):
        session_repository.clear()
        audio_backend_manager._active_pipelines.clear()
        audio_backend_manager._active_bridges.clear()

    def tearDown(self):
        session_repository.clear()
        audio_backend_manager._active_pipelines.clear()
        audio_backend_manager._active_bridges.clear()

    def test_route_capture_state_lifecycle_including_loss_reconnect_and_cancel(self):
        """Verifies GET /capture-state across start, pause, resume, device loss, reconnect, cancel, and stop."""
        sid = "test-ind-route-1"
        create_res = run_sync(create_session(SessionCreateRequest(session_id=sid)))
        self.assertEqual(create_res.status_code if hasattr(create_res, "status_code") else create_res.state, SessionState.CREATED)

        init_res = run_sync(init_session_audio(sid))
        self.assertEqual(init_res.state, SessionState.ACTIVE)

        # 1. Start -> RECORDING
        data = run_sync(get_session_audio_capture_state(sid))
        self.assertEqual(data["capture_state"], "RECORDING")
        self.assertTrue(data["is_capturing"])
        self.assertFalse(data["has_error"])

        # 2. Pause -> PAUSED
        pause_data = run_sync(pause_session_audio_capture(sid))
        self.assertEqual(pause_data["capture_state"], "PAUSED")
        data2 = run_sync(get_session_audio_capture_state(sid))
        self.assertEqual(data2["capture_state"], "PAUSED")
        self.assertFalse(data2["is_capturing"])

        # 3. Resume -> RECORDING
        resume_data = run_sync(resume_session_audio_capture(sid))
        self.assertEqual(resume_data["capture_state"], "RECORDING")
        data3 = run_sync(get_session_audio_capture_state(sid))
        self.assertEqual(data3["capture_state"], "RECORDING")
        self.assertTrue(data3["is_capturing"])

        # 4. Device loss -> STOPPED with ERROR metadata
        pipeline = audio_backend_manager._active_pipelines[sid]
        pipeline.device.disconnect("Hardware lost")
        pipeline.handle_device_loss()
        loss_data = run_sync(get_session_audio_capture_state(sid))
        self.assertEqual(loss_data["capture_state"], "STOPPED")
        self.assertEqual(loss_data["lifecycle_state"], "ERROR")
        self.assertTrue(loss_data["has_error"])
        self.assertFalse(loss_data["is_capturing"])

        # 5. Reconnect -> RECORDING and error cleared
        self.assertTrue(pipeline.reconnect_device(resume_capture=True))
        recon_data = run_sync(get_session_audio_capture_state(sid))
        self.assertEqual(recon_data["capture_state"], "RECORDING")
        self.assertFalse(recon_data["has_error"])
        self.assertTrue(recon_data["is_capturing"])

        # 6. Stop -> STOPPED
        stop_data = run_sync(stop_session_audio_capture(sid))
        self.assertEqual(stop_data["capture_state"], "STOPPED")

        # 7. Cancel route -> STOPPED
        sid2 = "test-ind-route-cancel"
        run_sync(create_session(SessionCreateRequest(session_id=sid2)))
        run_sync(init_session_audio(sid2))
        run_sync(cancel_session_audio(sid2, reason="user_abort"))
        cancel_data = run_sync(get_session_audio_capture_state(sid2))
        self.assertEqual(cancel_data["capture_state"], "STOPPED")
        self.assertFalse(cancel_data["is_capturing"])


if __name__ == "__main__":
    unittest.main()
