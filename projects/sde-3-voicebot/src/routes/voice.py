"""Voice and Speech-to-Text streaming route handlers (SSE)."""
import asyncio
import base64
import json
import logging
from typing import Any, AsyncGenerator, Dict, Optional
import uuid
from fastapi import APIRouter, Header, Query, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from src.audio.mock_source import MockMicrophone
from src.core.errors import SessionNotFoundError
from src.repositories.session_repository import session_repository
from src.schemas.audio import AudioError, AudioFormat
from src.voice_stt.fake_transcriber import DeterministicFakeTranscriber
from src.voice_stt.fixtures import get_fixture
from src.voice_stt.schemas import TranscriptEventType

logger = logging.getLogger("backend.voice")
router = APIRouter(tags=["Voice & Audio Stream"])


class VoiceTranscribeRequest(BaseModel):
    session_id: str = Field(..., description="Active session ID")
    audio_data: Optional[str] = Field(default=None, description="Base64 or raw audio payload")
    format: Optional[str] = Field(default="pcm", description="Audio format")
    fixture: Optional[str] = Field(default="A", description="Optional fixture ID (A-F)")
    spoken_text: Optional[str] = Field(default=None, description="Optional browser-recognized speech text paired with recorded audio")


@router.post(
    "/voice/transcribe",
    summary="Transcribe audio or replay voice STT fixture",
    description="Processes microphone audio through DeterministicFakeTranscriber / canonical STT fixture and appends voice_transcription event to session.",
    status_code=status.HTTP_200_OK,
)
async def transcribe_voice(
    request: VoiceTranscribeRequest,
) -> Dict[str, Any]:
    """Transcribes audio input and persists the resulting transcription into the active session."""
    session = session_repository.get(request.session_id)
    if not session:
        raise SessionNotFoundError(request.session_id)

    audio_bytes_received = 0
    decoded_bytes = b""
    if request.audio_data:
        raw_payload = request.audio_data.split(",", 1)[-1]
        try:
            decoded_bytes = base64.b64decode(raw_payload, validate=False)
            audio_bytes_received = len(decoded_bytes)
        except Exception:
            decoded_bytes = request.audio_data.encode("utf-8", errors="ignore")
            audio_bytes_received = len(decoded_bytes)

    if request.spoken_text and request.spoken_text.strip():
        # Run recognized speech paired with audio through supported DeterministicFakeTranscriber
        spoken_clean = request.spoken_text.strip()
        word_count = max(1, len(spoken_clean.split()))
        transcriber = DeterministicFakeTranscriber(script=[spoken_clean])
        transcriber.initialize(session_id=request.session_id)
        payload_bytes = decoded_bytes or b"\x00\x00"
        chunk_size = max(2, (len(payload_bytes) // word_count) & ~1)
        audio_slices = []
        for i in range(word_count):
            slice_bytes = payload_bytes[i * chunk_size : (i + 1) * chunk_size] or b"\x00\x00"
            if len(slice_bytes) % 2 != 0:
                slice_bytes += b"\x00"
            audio_slices.append(slice_bytes)
        events = list(transcriber.transcribe_stream(audio_slices))
        final_evts = [e for e in events if e.segment and e.segment.is_final]
        text = final_evts[-1].segment.text if final_evts else spoken_clean
        confidence = final_evts[-1].segment.confidence if final_evts else 0.96
    else:
        try:
            stt_fixture = get_fixture(request.fixture or "A")
            final_events = [e for e in stt_fixture.events if e.segment and e.segment.is_final]
            text = stt_fixture.expected_transcript or (
                final_events[-1].segment.text if final_events else "Why is this application showing this error?"
            )
            confidence = final_events[-1].segment.confidence if final_events else 0.97
        except Exception:
            text = "Why is this application showing this error?"
            confidence = 0.97

    # Record event in session event log
    session_event = session_repository.add_event(
        session_id=request.session_id,
        event_type="voice_transcription",
        payload={
            "transcript": text,
            "confidence": confidence,
            "is_final": True,
            "format": request.format,
            "audio_bytes_received": audio_bytes_received,
        },
    )

    return {
        "request_id": f"req-stt-{uuid.uuid4().hex[:8]}",
        "transcript": text,
        "confidence": confidence,
        "is_final": True,
        "audio_bytes_received": audio_bytes_received,
        "event_id": session_event.event_id,
        "session_id": request.session_id,
    }


@router.get("/voice/stream")
async def stream_voice_events(
    fixture: str = Query("A", description="Fixture ID (A, B, C, D, E, F)"),
    speed: int = Query(80, description="Pacing speed in ms between events"),
    session_id: Optional[str] = Query(None, description="Optional active Session ID to associate events with"),
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    last_event_id_query: Optional[str] = Query(None, alias="last_event_id"),
):
    """Stream real-time Speech-to-Text events via Server-Sent Events (SSE)."""
    try:
        stt_fixture = get_fixture(fixture)
        events = list(stt_fixture.events)
    except Exception:
        # Fallback to fixture A
        stt_fixture = get_fixture("A")
        events = list(stt_fixture.events)

    resume_id = (last_event_id or last_event_id_query or "").strip()
    if resume_id:
        found_idx = next(
            (i for i, ev in enumerate(events) if ev.event_id == resume_id or str(ev.sequence_number) == resume_id),
            None,
        )
        if found_idx is not None:
            events = events[found_idx + 1 :]

    async def event_generator() -> AsyncGenerator[str, None]:
        for idx, evt in enumerate(events):
            await asyncio.sleep(max(10, speed) / 1000.0)
            
            event_type = evt.event_type.value
            if event_type == "error":
                event_type = "error_event"

            payload = {
                "type": event_type,
                "event_id": evt.event_id,
                "sequence_number": evt.sequence_number,
                "timestamp": evt.timestamp,
            }

            if evt.segment:
                payload.update({
                    "segment_id": evt.segment.segment_id,
                    "text": evt.segment.text,
                    "confidence": evt.segment.confidence,
                    "start_time": evt.segment.start_time,
                    "end_time": evt.segment.end_time,
                    "is_final": evt.segment.is_final,
                    "language": evt.segment.language,
                })

            if evt.error:
                payload["error"] = {
                    "code": evt.error.code,
                    "message": evt.error.message,
                    "retryable": evt.error.retryable,
                }

            payload["telemetry"] = {
                "chunks_processed": idx + 1,
                "chunks_streamed": idx + 1,
                "events_processed": idx + 1,
            }

            if evt.segment and evt.segment.is_final and session_id:
                try:
                    session_repository.add_event(
                        session_id=session_id,
                        event_type="voice_transcription",
                        payload={
                            "source_event_id": evt.event_id,
                            "segment_id": evt.segment.segment_id,
                            "transcript": evt.segment.text,
                            "confidence": evt.segment.confidence,
                            "is_final": True,
                            "start_time": evt.segment.start_time,
                            "end_time": evt.segment.end_time,
                        },
                    )
                except Exception as log_err:
                    logger.warning("Could not persist streamed event to session %s: %s", session_id, log_err)

            yield f"id: {evt.event_id}\ndata: {json.dumps(payload)}\n\n"

        # Emit completion delimiter
        await asyncio.sleep(max(20, speed) / 1000.0)
        done_payload = {
            "type": "done",
            "telemetry": {
                "chunks_processed": len(events),
                "events_processed": len(events),
            },
        }
        yield f"data: {json.dumps(done_payload)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Access-Control-Allow-Origin": "*",
        },
    )


@router.get("/stream")
async def stream_audio_events(
    sample_rate: int = Query(16000, description="Sample rate in Hz"),
    channels: int = Query(1, description="Channels: 1 for mono, 2 for stereo"),
    chunk_ms: float = Query(20.0, description="Chunk duration in ms"),
    frequency: float = Query(440.0, description="Tone frequency in Hz"),
    duration: float = Query(10.0, description="Max stream duration in seconds"),
    realtime: bool = Query(True, description="Paced real-time simulation"),
):
    """Stream real-time AudioChunk metadata and PCM waveform data via Server-Sent Events (SSE)."""
    try:
        audio_format = AudioFormat(sample_rate=sample_rate, channels=channels)
        mic = MockMicrophone(
            audio_format=audio_format,
            chunk_duration_ms=chunk_ms,
            frequency_hz=frequency,
            amplitude=0.7,
            total_duration_sec=duration,
        )
    except AudioError as err:
        return JSONResponse(status_code=400, content=err.to_dict())

    async def event_generator() -> AsyncGenerator[str, None]:
        chunk_interval = chunk_ms / 1000.0
        while mic.is_active:
            chunk = mic.read_chunk()
            if chunk is None:
                yield f"data: {json.dumps({'done': True})}\n\n"
                break

            pcm_bytes = chunk.data
            samples = []
            step = max(2, len(pcm_bytes) // 32)
            for i in range(0, len(pcm_bytes) - 1, step):
                val = int.from_bytes(pcm_bytes[i : i + 2], byteorder="little", signed=True)
                samples.append(round(val / 32768.0, 3))

            chunk_payload = {
                "sequence_id": chunk.sequence_id,
                "timestamp": round(chunk.timestamp, 4),
                "size_bytes": chunk.size_bytes,
                "duration_ms": round(chunk.duration_ms, 1),
                "num_samples": chunk.num_samples,
                "sample_rate": chunk.format.sample_rate,
                "channels": chunk.format.channels,
                "encoding": chunk.format.encoding,
                "samples": samples,
            }
            yield f"data: {json.dumps(chunk_payload)}\n\n"

            if realtime:
                await asyncio.sleep(chunk_interval)
            else:
                await asyncio.sleep(0.001)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Access-Control-Allow-Origin": "*",
        },
    )
