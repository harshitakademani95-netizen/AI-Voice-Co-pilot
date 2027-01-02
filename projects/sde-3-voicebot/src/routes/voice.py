"""Provider-backed voice transcription endpoint for the documented voice contract."""
from __future__ import annotations

import base64
import binascii
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from src.audio.pipeline import AudioPipeline
from src.core.errors import SessionNotFoundError
from src.repositories.session_repository import session_repository
from src.models.session import SessionState
from src.schemas.audio import AudioChunk, AudioFormat
from src.voice_stt.whisper_adapter import LocalWhisperAdapter
from src.voice_stt.schemas import TranscriptEventType

router = APIRouter(prefix="/voice", tags=["Voice"])
MAX_AUDIO_BYTES = 15 * 1024 * 1024


class VoiceTranscriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=128)
    audio_data: str = Field(min_length=1)
    format: Literal["pcm", "wav", "webm"] = "webm"
    language_code: str = Field(default="en", min_length=2, max_length=16)


class VoiceTranscriptionResponse(BaseModel):
    request_id: str
    session_id: str
    status: Literal["completed"]
    transcript: str
    confidence: float
    detected_language: str


@router.post("/transcribe", response_model=VoiceTranscriptionResponse)
def transcribe_voice(
    request: VoiceTranscriptionRequest,
    x_correlation_id: str | None = Header(default=None, alias="X-Correlation-ID"),
) -> VoiceTranscriptionResponse:
    """Decode a bounded in-memory payload and transcribe it with local Whisper."""
    try:
        session = session_repository.get(request.session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="The specified session was not found.") from exc
    if session.state == SessionState.EXPIRED:
        raise HTTPException(status_code=410, detail="The session has expired. Start a new session before transcribing.")
    if session.state != SessionState.ACTIVE:
        raise HTTPException(status_code=409, detail=f"The session is {session.state.value}; transcription requires an active session.")
    if len(request.audio_data) > (MAX_AUDIO_BYTES * 4 // 3) + 8:
        raise HTTPException(status_code=422, detail="Audio payload exceeds the 15 MiB limit.")
    try:
        audio = base64.b64decode(request.audio_data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="audio_data must be valid base64.") from exc
    if not audio:
        raise HTTPException(status_code=400, detail="audio_data must not be empty.")
    if len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=422, detail="Audio payload exceeds the 15 MiB limit.")

    adapter = LocalWhisperAdapter(model_size=None)
    try:
        import numpy as np
        adapter.config.language = request.language_code
        samples, sample_rate = adapter.decode_audio(audio, request.format)
        pipeline = AudioPipeline(
            session_id=request.session_id,
            correlation_id=x_correlation_id or f"corr-{request.session_id}",
            format=AudioFormat(sample_rate=sample_rate, channels=1, sample_width=2),
        )
        bridge = pipeline.attach_transcription(transcriber=adapter)
        frame_samples = max(1, sample_rate // 50)  # Existing W1 20 ms chunk cadence.
        for sequence, offset in enumerate(range(0, len(samples), frame_samples)):
            frame = samples[offset:offset + frame_samples]
            if len(frame) < frame_samples:
                frame = np.pad(frame, (0, frame_samples - len(frame)))
            pcm = np.clip(frame * 32767.0, -32768, 32767).astype("<i2").tobytes()
            pipeline.process_chunk_direct(AudioChunk(
                sequence_id=sequence,
                timestamp=sequence * 0.02,
                format=pipeline.format,
                data=pcm,
                metadata={"session_id": request.session_id, "correlation_id": pipeline.correlation_id},
            ))
        # A short in-memory silence tail lets the existing VAD emit SPEECH_END and
        # the existing bridge flush the final STT segment after the user stops.
        silence_frames = max(1, round(0.2 / 0.02))
        for index in range(silence_frames):
            sequence = (len(samples) + frame_samples - 1) // frame_samples + index
            pipeline.process_chunk_direct(AudioChunk(
                sequence_id=sequence,
                timestamp=sequence * 0.02,
                format=pipeline.format,
                data=np.zeros(frame_samples, dtype="<i2").tobytes(),
                metadata={"session_id": request.session_id, "correlation_id": pipeline.correlation_id},
            ))
        if adapter.get_status().last_error is not None:
            raise RuntimeError("Local speech transcription failed.")
        segments = bridge.get_final_segments()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Local speech transcription failed.") from exc
    finally:
        adapter.close()

    return VoiceTranscriptionResponse(
        request_id=uuid4().hex,
        session_id=request.session_id,
        status="completed",
        transcript=" ".join(segment.text for segment in segments),
        confidence=(sum(segment.confidence for segment in segments) / len(segments)) if segments else 0.0,
        detected_language=segments[0].language if segments else request.language_code,
    )
