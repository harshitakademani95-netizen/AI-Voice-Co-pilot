import base64

from src.routes import voice
from src.routes.voice import VoiceTranscriptionRequest
from src.repositories.session_repository import InMemorySessionRepository
from src.models.session import SessionState
from src.voice_stt.schemas import TranscriptEvent, TranscriptEventType, TranscriptSegment


class StubWhisperAdapter:
    def __init__(self, **kwargs):
        self.config = type("Config", (), {"language": "en"})()

    def initialize(self, session_id=None):
        self.session_id = session_id

    def decode_audio(self, audio, audio_format):
        assert audio == b"audio-payload"
        assert audio_format == "webm"
        import numpy as np
        return np.full(3200, 0.2, dtype=np.float32), 16000

    def transcribe_chunk(self, chunk, is_last=False):
        return []

    def flush(self):
        return [TranscriptEvent(
            event_type=TranscriptEventType.FINAL,
            sequence_number=0,
            session_id=self.session_id,
            segment=TranscriptSegment(text="hello", start_time=0, end_time=1, confidence=0.9, is_final=True),
        )]

    def get_status(self):
        return type("Status", (), {"last_error": None})()

    def close(self):
        pass


def test_voice_route_uses_documented_fields_and_returns_session(monkeypatch):
    repository = InMemorySessionRepository()
    repository.create("session-route")
    repository.transition("session-route", SessionState.ACTIVE)
    monkeypatch.setattr(voice, "session_repository", repository)
    monkeypatch.setattr(voice, "LocalWhisperAdapter", StubWhisperAdapter)
    request = VoiceTranscriptionRequest(
        session_id="session-route",
        audio_data=base64.b64encode(b"audio-payload").decode(),
        format="webm",
    )

    response = voice.transcribe_voice(request, x_correlation_id=None)

    assert response.session_id == "session-route"
    assert response.transcript == "hello"
    assert response.confidence == 0.9


def test_voice_route_rejects_invalid_base64(monkeypatch):
    repository = InMemorySessionRepository()
    repository.create("session-route")
    repository.transition("session-route", SessionState.ACTIVE)
    monkeypatch.setattr(voice, "session_repository", repository)
    request = VoiceTranscriptionRequest(session_id="session-route", audio_data="***", format="webm")
    try:
        voice.transcribe_voice(request, x_correlation_id=None)
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 400
    else:
        raise AssertionError("invalid base64 must be rejected")


def test_voice_route_requires_existing_session(monkeypatch):
    monkeypatch.setattr(voice, "session_repository", InMemorySessionRepository())
    request = VoiceTranscriptionRequest(session_id="missing", audio_data=base64.b64encode(b"x").decode(), format="webm")
    try:
        voice.transcribe_voice(request, x_correlation_id=None)
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 404
    else:
        raise AssertionError("unknown session must be rejected")


def test_voice_route_rejects_expired_session(monkeypatch):
    repository = InMemorySessionRepository()
    repository.create("session-expired")
    repository.transition("session-expired", SessionState.EXPIRED)
    monkeypatch.setattr(voice, "session_repository", repository)
    request = VoiceTranscriptionRequest(session_id="session-expired", audio_data=base64.b64encode(b"x").decode(), format="webm")
    try:
        voice.transcribe_voice(request, x_correlation_id=None)
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 410
    else:
        raise AssertionError("expired session must be rejected")


def test_voice_route_rejects_non_active_session(monkeypatch):
    repository = InMemorySessionRepository()
    repository.create("session-created")
    monkeypatch.setattr(voice, "session_repository", repository)
    request = VoiceTranscriptionRequest(session_id="session-created", audio_data=base64.b64encode(b"x").decode(), format="webm")
    try:
        voice.transcribe_voice(request, x_correlation_id=None)
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 409
    else:
        raise AssertionError("non-active session must be rejected")


def test_api_registers_documented_versioned_voice_route():
    from src.app import create_app

    schema = create_app().openapi()
    operation = schema["paths"]["/api/v1/voice/transcribe"]["post"]
    request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert request_schema["$ref"].endswith("VoiceTranscriptionRequest")
    assert "/api/v1/voice/transcribe" in schema["paths"]
