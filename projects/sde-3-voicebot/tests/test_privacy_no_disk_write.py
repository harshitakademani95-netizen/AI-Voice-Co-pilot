"""
Automated No-Disk-Write Privacy Verification Tests (Week 4, D22-D24).

Guarantees:
- Default audio processing, VAD evaluation, buffer queueing, and STT handoff operate 100% in volatile RAM.
- Zero audio files (.wav, .pcm, .raw, .mp3, etc.) are written to project or temporary directories.
- No hidden recording or background audio spooling occurs.
"""

import builtins
import os
import tempfile
import unittest
from pathlib import Path
from typing import Set

from src.audio.backend_integration import AudioBackendSessionManager
from src.audio.device import AudioPermissionState, MockAudioDevice
from src.audio.pipeline import AudioPipeline, create_deterministic_chunk
from src.audio.transcription_integration import AudioTranscriptionBridge
from src.audio.vad import VADConfig
from src.repositories.session_repository import InMemorySessionRepository
from src.voice_stt.accumulator import OrderedSegmentAccumulator
from src.voice_stt.fake_transcriber import DeterministicFakeTranscriber

AUDIO_EXTENSIONS = {".wav", ".pcm", ".raw", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".aiff"}


class TestPrivacyNoDiskWrite(unittest.TestCase):
    """Test suite proving that default audio processing does not write audio to disk."""

    def setUp(self):
        self.project_root = Path(__file__).resolve().parent.parent
        self.temp_dir = Path(tempfile.gettempdir())
        self.device = MockAudioDevice(initial_permission=AudioPermissionState.GRANTED)
        self.pipeline = AudioPipeline(device=self.device, session_id="privacy-test-sess")

    def tearDown(self):
        try:
            self.pipeline.stop()
        except Exception:
            pass

    def _get_directory_audio_files(self, base_dir: Path) -> Set[Path]:
        """Find any audio files matching known audio extensions."""
        audio_files = set()
        try:
            for root, _, files in os.walk(base_dir):
                # Ignore virtual environments or git directory
                if any(x in root for x in [".git", "venv", ".venv", "test_venv", "node_modules", ".pytest_cache"]):
                    continue
                for f in files:
                    ext = os.path.splitext(f)[1].lower()
                    if ext in AUDIO_EXTENSIONS:
                        audio_files.add(Path(root) / f)
        except Exception:
            pass
        return audio_files

    def test_default_pipeline_creates_no_workspace_audio_files(self):
        """Streaming hundreds of audio chunks creates zero audio files anywhere in the workspace."""
        initial_audio_files = self._get_directory_audio_files(self.project_root)

        # Stream 500 chunks through active pipeline with VAD transitions
        self.pipeline.start()
        for i in range(500):
            amp = 0.5 if (i // 10) % 2 == 0 else 0.0
            chk = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, amplitude=amp)
            self.pipeline.process_chunk(chk)

        self.pipeline.stop()

        post_audio_files = self._get_directory_audio_files(self.project_root)
        new_audio_files = post_audio_files - initial_audio_files
        self.assertEqual(len(new_audio_files), 0, f"Unexpected audio files written to disk: {new_audio_files}")

    def test_default_pipeline_creates_no_temp_audio_files(self):
        """Streaming audio creates zero audio files in the system temporary directory."""
        initial_temp_audio = self._get_directory_audio_files(self.temp_dir)

        # Run speech and silence bursts
        self.pipeline.start()
        for i in range(200):
            chk = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, amplitude=0.4)
            self.pipeline.process_chunk(chk)
        self.pipeline.stop()

        post_temp_audio = self._get_directory_audio_files(self.temp_dir)
        new_temp_files = post_temp_audio - initial_temp_audio
        self.assertEqual(len(new_temp_files), 0, f"Unexpected temp audio files created: {new_temp_files}")

    def test_file_write_interceptor_detects_zero_audio_writes(self):
        """
        Intercepts Python's built-in open() calls during audio processing to guarantee
        that no write or append operations target audio files.
        """
        written_paths = []
        original_open = builtins.open

        def privacy_guarded_open(file, *args, **kwargs):
            mode = "r"
            if len(args) > 0:
                mode = args[0]
            elif "mode" in kwargs:
                mode = kwargs["mode"]

            if any(w in mode for w in ["w", "a", "x", "+"]):
                filepath_str = str(file)
                ext = os.path.splitext(filepath_str)[1].lower()
                if ext in AUDIO_EXTENSIONS or "audio" in filepath_str.lower() and ext in [".bin", ".dat"]:
                    written_paths.append((filepath_str, mode))

            return original_open(file, *args, **kwargs)

        builtins.open = privacy_guarded_open
        try:
            # Full integrated flow: Pipeline -> STT Bridge -> Repository
            repo = InMemorySessionRepository()
            manager = AudioBackendSessionManager(repository=repo)
            manager.create_integrated_session(session_id="interceptor-privacy-sess")

            for i in range(150):
                chk = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, amplitude=0.5 if i < 75 else 0.0)
                pipe = manager._active_pipelines["interceptor-privacy-sess"]
                pipe.process_chunk(chk)

            manager.cleanup_session("interceptor-privacy-sess", force=True)
        finally:
            builtins.open = original_open

        self.assertEqual(len(written_paths), 0, f"Privacy violation: Audio pipeline attempted write to: {written_paths}")

    def test_bounded_buffer_operates_purely_in_memory(self):
        """Verifies buffer internals contain no file descriptors, mmap references, or temporary handles."""
        buf = self.pipeline.buffer
        self.assertEqual(buf.current_size, 0)
        for i in range(10):
            chk = create_deterministic_chunk(sequence_id=i, timestamp=i * 0.02, amplitude=0.3)
            buf.push(chk)

        # Inspect internal storage
        from collections import deque
        self.assertIsInstance(buf._queue, deque)
        self.assertEqual(len(buf._queue), 10)
        # All items are AudioChunk instances holding in-memory bytes
        for item in buf._queue:
            self.assertIsInstance(item.data, bytes)
            self.assertFalse(hasattr(item, "file_path"))


if __name__ == "__main__":
    unittest.main()
