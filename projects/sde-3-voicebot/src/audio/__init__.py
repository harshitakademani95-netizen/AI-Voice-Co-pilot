"""
Audio Pipeline Components for AI Voice Copilot.

Week 1 & Week 2 Exports:
- AudioChunker: Deterministic chunking utility.
- MockMicrophone: Simulated microphone audio source.
- Device Adapter & Permissions :
    - AudioPermissionState
    - AudioDeviceInfo
    - AudioDeviceInterface
    - MockAudioDevice
- Lifecycle Controller :
    - AudioLifecycleState
    - AudioLifecycleController
- Voice Activity Detection :
    - VADEventType
    - VADConfig
    - VADEvent
    - VADInterface
    - MockVAD
- Bounded Audio Buffer:
    - BufferPushStatus
    - BufferPushResult
    - BufferMetrics
    - BoundedAudioBuffer
- Audio Pipeline & Fixtures :
    - AudioPipeline
    - create_deterministic_chunk
    - generate_speech_fixture
    - generate_silence_fixture
    - generate_noise_burst_fixture
"""

from src.audio.buffer import (
    BoundedAudioBuffer,
    BufferMetrics,
    BufferPushResult,
    BufferPushStatus,
)
from src.audio.chunker import AudioChunker
from src.audio.device import (
    AudioDeviceInfo,
    AudioDeviceInterface,
    AudioPermissionState,
    MockAudioDevice,
)
from src.audio.fixtures import (
    create_normal_audio_fixture,
    create_long_duration_audio_fixture,
    create_silence_fixture,
    create_noise_burst_fixture,
    create_sequence_gap_fixture,
    create_duplicate_chunk_fixture,
    create_device_disconnect_fixture,
    create_successful_reconnection_fixture,
    create_failed_reconnection_fixture,
    create_no_device_available_fixture,
    create_permission_denied_fixture,
    create_cancellation_fixture,
    create_speech_transitions_fixture,
    create_buffer_overflow_fixture,
)
from src.audio.lifecycle import (
    AudioCaptureIndicatorState,
    AudioLifecycleController,
    AudioLifecycleState,
)
from src.audio.mock_source import MockMicrophone
from src.audio.pipeline import (
    AudioPipeline,
    create_deterministic_chunk,
    generate_noise_burst_fixture,
    generate_silence_fixture,
    generate_speech_fixture,
)
from src.schemas.audio import (
    AudioChunk,
    AudioError,
    AudioEvent,
    AudioEventType,
    AudioFormat,
)
from src.audio.vad import (
    MockVAD,
    VADConfig,
    VADEvent,
    VADEventType,
    VADInterface,
)


def __getattr__(name: str):
    """Lazy import for optional downstream integration bridges."""
    if name == "AudioTranscriptionBridge":
        from src.audio.transcription_integration import AudioTranscriptionBridge
        return AudioTranscriptionBridge
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")

__all__ = [
    # Week 1
    "AudioChunker",
    "MockMicrophone",
    # Week 2 - Device Adapter
    "AudioPermissionState",
    "AudioDeviceInfo",
    "AudioDeviceInterface",
    "MockAudioDevice",
    # Week 2 - Lifecycle
    "AudioLifecycleState",
    "AudioLifecycleController",
    "AudioCaptureIndicatorState",
    # Week 2 - VAD
    "VADEventType",
    "VADConfig",
    "VADEvent",
    "VADInterface",
    "MockVAD",
    # Week 2 - Buffer
    "BufferPushStatus",
    "BufferPushResult",
    "BufferMetrics",
    "BoundedAudioBuffer",
    # Week 2 - Pipeline
    "AudioPipeline",
    "create_deterministic_chunk",
    "generate_speech_fixture",
    "generate_silence_fixture",
    "generate_noise_burst_fixture",
    # Week 3 - Normalized Audio Events (D15-D21)
    "AudioEvent",
    "AudioEventType",
    "AudioTranscriptionBridge",
    # Week 4 - Regression Fixtures (D28-D29)
    "create_normal_audio_fixture",
    "create_long_duration_audio_fixture",
    "create_silence_fixture",
    "create_noise_burst_fixture",
    "create_sequence_gap_fixture",
    "create_duplicate_chunk_fixture",
    "create_device_disconnect_fixture",
    "create_successful_reconnection_fixture",
    "create_failed_reconnection_fixture",
    "create_no_device_available_fixture",
    "create_permission_denied_fixture",
    "create_cancellation_fixture",
    "create_speech_transitions_fixture",
    "create_buffer_overflow_fixture",
]
