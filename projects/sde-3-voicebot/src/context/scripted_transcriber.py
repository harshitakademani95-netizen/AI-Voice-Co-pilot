"""
Workstream W3: Context & Reasoning
Deterministic Scripted Transcriber for W3 Integration Tests and Demos

Moved from W2's src/voice_stt/fake_transcriber.py to keep W2 and W3 modules separate.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:
    try:
        from src.schemas.audio import AudioChunk
    except ImportError:
        from schemas.audio import AudioChunk

try:
    from voice_stt.adapter import (
        BaseSTTAdapter,
        STTAdapterConfig,
        STTAdapterState,
    )
    from voice_stt.schemas import (
        TranscriptEvent,
        TranscriptEventType,
        TranscriptSegment,
    )
except ImportError:
    from src.voice_stt.adapter import (
        BaseSTTAdapter,
        STTAdapterConfig,
        STTAdapterState,
    )
    from src.voice_stt.schemas import (
        TranscriptEvent,
        TranscriptEventType,
        TranscriptSegment,
    )


class ScriptedTranscriber(BaseSTTAdapter):
    """
    Deterministic scripted STT adapter for integration testing and demos.
    Transcribes audio chunks into a predetermined transcript string without external APIs.
    """

    def __init__(
        self,
        scripted_text: str = "check task status for audit",
        config: Optional[STTAdapterConfig] = None,
    ) -> None:
        super().__init__(config=config)
        self.scripted_text = scripted_text

    def reset(self) -> None:
        """Reset internal sequence counters and pointers to ensure repeatability."""
        self._chunks_processed = 0
        self._events_emitted = 0
        self._state = STTAdapterState.READY

    def transcribe_chunk(
        self,
        chunk: AudioChunk | bytes,
        is_last: bool = False,
    ) -> List[TranscriptEvent]:
        self._chunks_processed += 1
        self._state = STTAdapterState.PROCESSING
        events: List[TranscriptEvent] = []

        raw_metadata = getattr(chunk, "metadata", None)
        chunk_metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        chunk_sequence_id = getattr(chunk, "sequence_id", self._chunks_processed)

        effective_is_last = bool(is_last or chunk_metadata.get("is_last", False))

        if effective_is_last:
            seg_id = f"seg-{hashlib.sha256(self.scripted_text.encode()).hexdigest()[:8]}"
            seg = TranscriptSegment(
                segment_id=seg_id,
                text=self.scripted_text,
                start_time=0.0,
                end_time=0.5,
                confidence=0.99,
                is_final=True,
                language="en",
            )
            self._events_emitted += 1
            events.append(
                TranscriptEvent(
                    event_id=f"evt-{self._events_emitted:04d}",
                    event_type=TranscriptEventType.FINAL,
                    sequence_number=self._events_emitted,
                    timestamp=0.5,
                    session_id=self._session_id,
                    segment=seg,
                    metadata={"chunk_sequence_id": chunk_sequence_id},
                )
            )
            self._events_emitted += 1
            events.append(
                TranscriptEvent(
                    event_id=f"evt-{self._events_emitted:04d}",
                    event_type=TranscriptEventType.STREAM_COMPLETED,
                    sequence_number=self._events_emitted,
                    timestamp=0.5,
                    session_id=self._session_id,
                    metadata={"chunk_sequence_id": chunk_sequence_id},
                )
            )
            self._state = STTAdapterState.READY
        return events
