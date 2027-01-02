from types import SimpleNamespace

from src.voice_stt.schemas import TranscriptEventType
from src.voice_stt.whisper_adapter import LocalWhisperAdapter


class FakeWhisperModel:
    def __init__(self, raises=False):
        self.raises = raises

    def transcribe(self, samples, **kwargs):
        if self.raises:
            raise TimeoutError("provider details should not leak")
        return [SimpleNamespace(text=" recognized words ", start=0.0, end=0.8, avg_logprob=-0.1)], SimpleNamespace(language="en")


def test_local_whisper_adapter_emits_session_scoped_final_event(monkeypatch):
    adapter = LocalWhisperAdapter(model=FakeWhisperModel())
    monkeypatch.setattr(adapter, "_decode", lambda data, audio_format: ([0.0, 0.1], 16000))
    adapter.initialize("session-a")

    events = adapter.transcribe_audio(b"encoded", "webm")

    assert [event.event_type for event in events] == [TranscriptEventType.FINAL, TranscriptEventType.STREAM_COMPLETED]
    assert events[0].session_id == "session-a"
    assert events[0].segment.text == "recognized words"
    assert events[0].sequence_number == 0
    assert events[1].sequence_number == 1


def test_local_whisper_adapter_returns_redacted_retryable_error(monkeypatch):
    adapter = LocalWhisperAdapter(model=FakeWhisperModel(raises=True))
    monkeypatch.setattr(adapter, "_decode", lambda data, audio_format: ([0.0], 16000))
    adapter.initialize("session-b")

    events = adapter.transcribe_audio(b"encoded", "webm")

    assert len(events) == 1
    assert events[0].event_type == TranscriptEventType.ERROR
    assert events[0].error.code == "WHISPER_TRANSCRIPTION_FAILED"
    assert "provider details" not in events[0].error.message


def test_local_whisper_raw_pcm_decode_is_in_memory():
    import numpy as np

    adapter = LocalWhisperAdapter(model=FakeWhisperModel())
    samples, rate = adapter._decode(b"\x00\x00\xff\x7f", "pcm")
    assert rate == 16000
    assert np.allclose(samples, [0.0, 32767 / 32768])
