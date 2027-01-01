"""Unit tests for W3 ScriptedTranscriber with shared src.schemas.audio.AudioChunk."""

from pathlib import Path
import sys
import unittest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
for p in (_SRC_DIR, _PROJECT_ROOT):
    p_str = str(p)
    if p_str not in sys.path:
        sys.path.insert(0, p_str)

from src.context.scripted_transcriber import ScriptedTranscriber
from src.schemas.audio import AudioChunk, AudioFormat
from src.voice_stt.adapter import STTAdapterState
from src.voice_stt.schemas import TranscriptEventType


class TestScriptedTranscriber(unittest.TestCase):
    """Verify ScriptedTranscriber works with shared W1 AudioChunk and metadata flags."""

    def test_scripted_transcriber_with_shared_audio_chunk(self) -> None:
        """Run ScriptedTranscriber on a shared src.schemas.audio.AudioChunk."""
        fmt = AudioFormat(sample_rate=16000, channels=1, sample_width=2)
        chunk = AudioChunk(
            sequence_id=7,
            timestamp=0.0,
            data=b"\x00\x00" * 1600,
            format=fmt,
        )
        self.assertFalse(hasattr(chunk, "is_last"))

        transcriber = ScriptedTranscriber(scripted_text="check task status for audit")
        transcriber.initialize()

        # Non-final chunk with default empty metadata emits no events
        interim_events = transcriber.transcribe_chunk(chunk)
        self.assertEqual(interim_events, [])
        self.assertEqual(transcriber.state, STTAdapterState.PROCESSING)

        # Final chunk via explicit is_last=True emits FINAL and STREAM_COMPLETED
        events = transcriber.transcribe_chunk(chunk, is_last=True)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].event_type, TranscriptEventType.FINAL)
        self.assertIsNotNone(events[0].segment)
        assert events[0].segment is not None
        self.assertEqual(events[0].segment.text, "check task status for audit")
        self.assertEqual(events[0].metadata.get("chunk_sequence_id"), 7)
        self.assertEqual(events[1].event_type, TranscriptEventType.STREAM_COMPLETED)
        self.assertEqual(events[1].metadata.get("chunk_sequence_id"), 7)
        self.assertEqual(transcriber.state, STTAdapterState.READY)

    def test_metadata_is_last_triggers_final_chunk_behavior(self) -> None:
        """Verify metadata['is_last'] triggers finalization and missing metadata falls back safely."""
        fmt = AudioFormat(sample_rate=16000, channels=1, sample_width=2)
        final_chunk = AudioChunk(
            sequence_id=3,
            timestamp=0.25,
            data=b"\x01\x00" * 1600,
            format=fmt,
            metadata={"is_last": True},
        )

        transcriber = ScriptedTranscriber(scripted_text="summarize audit findings")
        transcriber.initialize()

        # Raw bytes (no metadata attribute) must fall back safely without triggering finalization
        bytes_events = transcriber.transcribe_chunk(b"\x00\x00" * 100)
        self.assertEqual(bytes_events, [])

        # Chunk with metadata={"is_last": True} must trigger final-chunk behavior
        events = transcriber.transcribe_chunk(final_chunk)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].event_type, TranscriptEventType.FINAL)
        self.assertIsNotNone(events[0].segment)
        assert events[0].segment is not None
        self.assertEqual(events[0].segment.text, "summarize audit findings")
        self.assertEqual(events[0].metadata.get("chunk_sequence_id"), 3)
        self.assertEqual(events[1].event_type, TranscriptEventType.STREAM_COMPLETED)
        self.assertEqual(events[1].metadata.get("chunk_sequence_id"), 3)
        self.assertEqual(transcriber.state, STTAdapterState.READY)


if __name__ == "__main__":
    unittest.main()
