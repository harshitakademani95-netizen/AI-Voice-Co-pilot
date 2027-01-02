"""Optional local Whisper adapter implementing the shared BaseSTTAdapter contract.

The model and decoder are loaded only when this adapter is selected. No provider key
is used. Model files are managed by faster-whisper in its configured model cache.
"""
from __future__ import annotations

import io
import math
import os
import threading
import time
from functools import lru_cache
from typing import List, Optional
from uuid import uuid4

from .adapter import BaseSTTAdapter, STTAdapterConfig, STTAdapterState
from .schemas import (
    AudioChunk,
    STTErrorDetail,
    TranscriptEvent,
    TranscriptEventType,
    TranscriptSegment,
)

_INFERENCE_LOCK = threading.Lock()


@lru_cache(maxsize=2)
def _load_model(model_size: str, device: str, compute_type: str):
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "Local Whisper requires the optional faster-whisper package. "
            "Install it with `pip install faster-whisper`."
        ) from exc
    return WhisperModel(model_size, device=device, compute_type=compute_type)


class LocalWhisperAdapter(BaseSTTAdapter):
    """Transcribe complete utterances with a locally hosted faster-whisper model."""

    def __init__(
        self,
        config: Optional[STTAdapterConfig] = None,
        model=None,
        model_size: Optional[str] = None,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
    ) -> None:
        super().__init__(config)
        self.model_size = model_size or os.getenv("AIVC_WHISPER_MODEL", "base")
        self.device = device or os.getenv("AIVC_WHISPER_DEVICE", "cpu")
        self.compute_type = compute_type or os.getenv("AIVC_WHISPER_COMPUTE_TYPE", "int8")
        self._model = model
        self._audio: List[bytes] = []
        self._audio_format = "pcm"
        self._sequence_number = 0

    def initialize(self, session_id: Optional[str] = None) -> None:
        super().initialize(session_id)
        if self._model is None:
            self._model = _load_model(self.model_size, self.device, self.compute_type)

    def transcribe_chunk(self, chunk: AudioChunk | bytes, is_last: bool = False) -> List[TranscriptEvent]:
        if self.state not in (STTAdapterState.READY, STTAdapterState.PROCESSING):
            raise RuntimeError(f"Whisper adapter is not ready (state={self.state.value}).")
        if isinstance(chunk, AudioChunk):
            payload = chunk.data
        elif isinstance(chunk, (bytes, bytearray)):
            payload = bytes(chunk)
        else:
            raise TypeError(f"Expected AudioChunk or bytes, received {type(chunk).__name__}.")
        if payload:
            self._audio.append(payload)
            self._chunks_processed += 1
        return self.flush() if is_last else []

    def transcribe_audio(self, data: bytes, audio_format: str = "wav") -> List[TranscriptEvent]:
        """Transcribe one complete request payload without writing it to disk."""
        if audio_format not in {"pcm", "wav", "webm"}:
            raise ValueError(f"Unsupported audio format: {audio_format}.")
        self._audio = [data]
        self._audio_format = audio_format
        self._chunks_processed = 1
        return self.flush()

    def decode_audio(self, data: bytes, audio_format: str = "wav"):
        """Decode a browser payload to mono float PCM without a temporary file."""
        if audio_format not in {"pcm", "wav", "webm"}:
            raise ValueError(f"Unsupported audio format: {audio_format}.")
        return self._decode(data, audio_format)

    def flush(self) -> List[TranscriptEvent]:
        if not self._audio:
            return []
        self._state = STTAdapterState.PROCESSING
        try:
            samples, sample_rate = self._decode(b"".join(self._audio), self._audio_format)
            with _INFERENCE_LOCK:
                segments, info = self._model.transcribe(
                    samples,
                    language=self.config.language if self.config.language != "auto" else None,
                    beam_size=5,
                    vad_filter=False,
                )
                segments = list(segments)
            output: List[TranscriptEvent] = []
            for item in segments:
                text = item.text.strip()
                if not text:
                    continue
                avg_logprob = float(getattr(item, "avg_logprob", 0.0))
                confidence = min(1.0, max(0.0, math.exp(min(0.0, avg_logprob))))
                segment = TranscriptSegment(
                    segment_id=f"whisper-{uuid4().hex}",
                    text=text,
                    start_time=max(0.0, float(item.start)),
                    end_time=max(float(item.start), float(item.end)),
                    confidence=confidence,
                    is_final=True,
                    language=getattr(info, "language", None) or self.config.language,
                )
                output.append(self._event(TranscriptEventType.FINAL, segment=segment))
            output.append(self._event(TranscriptEventType.STREAM_COMPLETED))
            self._audio.clear()
            self._state = STTAdapterState.READY
            self._last_error = None
            return output
        except Exception as exc:
            self._audio.clear()
            self._state = STTAdapterState.ERROR
            self._last_error = STTErrorDetail(
                code="WHISPER_TRANSCRIPTION_FAILED",
                message="Local Whisper could not decode or transcribe the audio.",
                retryable=True,
                details={"cause": type(exc).__name__},
            )
            return [self._event(TranscriptEventType.ERROR, error=self._last_error)]

    def _event(self, event_type, segment=None, error=None) -> TranscriptEvent:
        self._events_emitted += 1
        event = TranscriptEvent(
            event_type=event_type,
            sequence_number=self._sequence_number,
            timestamp=time.time(),
            session_id=self.session_id,
            segment=segment,
            error=error,
        )
        self._sequence_number += 1
        return event

    def _decode(self, data: bytes, audio_format: str = "pcm"):
        import numpy as np

        if audio_format == "pcm":
            if len(data) % 2:
                raise ValueError("PCM payload must contain complete signed 16-bit samples.")
            return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0, self.config.sample_rate

        import av

        container = av.open(io.BytesIO(data), mode="r")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=self.config.sample_rate)
        frames = []
        for frame in container.decode(audio=0):
            for converted in resampler.resample(frame):
                frames.append(converted.to_ndarray().reshape(-1))
        for converted in resampler.resample(None):
            frames.append(converted.to_ndarray().reshape(-1))
        if not frames:
            raise ValueError("Audio stream contains no decodable samples.")
        pcm = np.concatenate(frames).astype(np.float32) / 32768.0
        return pcm, self.config.sample_rate

    def reset(self) -> None:
        self._audio.clear()
        self._sequence_number = 0
        self._chunks_processed = 0
        self._events_emitted = 0
        self._last_error = None
        if self._state != STTAdapterState.CLOSED:
            self._state = STTAdapterState.READY
