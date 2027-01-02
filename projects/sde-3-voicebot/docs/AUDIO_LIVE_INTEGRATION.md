# Live Audio & VAD Integration

## Microphone capture

The desktop web UI uses the browser `getUserMedia` permission prompt and `MediaRecorder`.
Audio is held in memory until the user stops recording, then submitted to the voice
transcription endpoint. The browser releases microphone tracks after stop, cancellation,
muting, or component unmount. Browser microphone capture requires HTTPS or localhost.

## Local Whisper

Install the optional provider with `pip install -r requirements-whisper.txt`. Configure:

```text
AIVC_WHISPER_MODEL=base
AIVC_WHISPER_DEVICE=cpu
AIVC_WHISPER_COMPUTE_TYPE=int8
```

The model is loaded lazily and cached in process memory. The first run may need to fetch
model weights into the library cache. No provider API key is required. The audio request
is sent to the local backend in memory as base64 JSON, decoded without creating an audio
file, and is not sent to an external STT service by this adapter. Model weight download
is a separate network operation.

### Windows installation and real-file checks

Use a Python 3.11 64-bit environment for the optional local provider (the audit machine
has Python 3.14.6, but no provider/decoder packages or real sample). If Python 3.11 is
not installed, install it from the official winget source, then reopen PowerShell. From
PowerShell in `projects/sde-3-voicebot`:

```powershell
# Run only if Python 3.11 is not already installed:
winget install --id Python.Python.3.11 --exact --source winget
py -3.11 -m venv .venv-whisper
.\.venv-whisper\Scripts\python.exe -m pip install --upgrade pip
.\.venv-whisper\Scripts\python.exe -m pip install -r requirements.txt -r requirements-whisper.txt
.\.venv-whisper\Scripts\python.exe -c "import av; from faster_whisper import WhisperModel; print('PyAV', av.__version__); print('Whisper import OK')"
```

Replace the sample path below with an actual speech recording. These commands exercise
the same adapter decoder and then load `base` and perform real inference:

```powershell
$env:AIVC_WHISPER_MODEL = 'base'
$env:AIVC_WHISPER_DEVICE = 'cpu'
$env:AIVC_WHISPER_COMPUTE_TYPE = 'int8'
.\.venv-whisper\Scripts\python.exe -c "from pathlib import Path; from src.voice_stt.whisper_adapter import LocalWhisperAdapter; p=Path(r'C:\path\to\actual-speech.webm'); a=LocalWhisperAdapter(); samples, rate=a.decode_audio(p.read_bytes(), 'webm'); print('decoded samples:', len(samples), 'sample rate:', rate); a.initialize('manual-real-inference'); events=a.transcribe_audio(p.read_bytes(), 'webm'); print('transcript:', ' '.join(e.segment.text for e in events if e.segment)); a.close()"
```

Successful import alone is not an inference check. Record the decoded sample count and
non-empty transcript output to establish real WebM decode and model inference. This was
not run in the current audit because dependencies and a speech sample were unavailable.

Set `VITE_MOCK_MODE=false` and optionally `VITE_API_BASE_URL` for the live API client.
The request uses the existing `TranscribeRequest` fields (`session_id`, `audio_data`,
`format`) and the documented `POST /api/v1/voice/transcribe` path.

## Integration boundary

The Context Engine endpoint remains owned by its team. The current app client uses the
documented `POST /api/v1/context` path and existing `ContextRequest` fields, but this
repository's backend does not currently implement that endpoint. Live voice transcription
can therefore be tested independently; a complete transcript-to-context-to-reasoning
vertical slice still depends on that endpoint and its agreed response schema.

The UI uses the browser Web Speech API for response playback when available. Calling the
interrupt control invokes `speechSynthesis.cancel()` and stops any active microphone
capture. A backend/desktop TTS provider can replace this browser playback behind the same
cancel-on-interrupt boundary.
