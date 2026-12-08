# Audio & VAD Device Troubleshooting Guide

**Workstream:** W1 — Audio & Voice Activity Detection  
**Team:** SDE 3  
**Project:** `projects/sde-3-voicebot/`  
**Target Audience:** Developers, Integrators, and Operators running the AI Voice Bot.

---

## Overview

This guide provides step-by-step diagnostic procedures, error code explanations, and recovery workflows for issues encountered in the audio ingestion, Voice Activity Detection (VAD), bounded buffer, and hardware/mock device layers.

The audio subsystem follows strict state invariants governed by `AudioLifecycleController` and `AudioPipeline`:
```
[IDLE] ---> [STARTING] ---> [RUNNING] <---> [PAUSED] ---> [STOPPING] ---> [STOPPED]
                                |
                                v
                             [ERROR]
```
The high-level capture indicator exposed to the frontend/UI reflects:
- **`RECORDING`**: Device actively capturing frames (`RUNNING`).
- **`PAUSED`**: Capture suspended (`PAUSED`).
- **`STOPPED`**: Inactive, terminated, or in an error state (`IDLE`, `STOPPED`, `ERROR`).

---

## 1. Quick Diagnostic Checklist

Before diving into specific error codes, run this quick diagnostic check:

```powershell
# 1. Run all audio unit tests
python -m unittest discover tests -p "test_audio_*.py" -v

# 2. Run the 13-point standalone quality evaluation
python -m src.audio.validation

# 3. Check performance and memory profiling metrics
python -m src.audio.profiler
```

### Expected Successful Diagnostic Output
When everything is healthy in mock mode:
- **Unit tests:** `Ran N tests ... OK` with zero failures or errors.
- **Validation suite:** `13/13 Checks Passed (100.0%)` and `VERDICT: PASS`.
- **Profiler:** All latency P99 values stay well under `20.0 ms` (typically `< 1.0 ms`), and memory stays strictly bounded (`Bounded: True`).

If all diagnostic checks pass, the core audio processing engine is 100% operational in mock mode.

### Device Compatibility & Availability Checks
Supported audio settings are defined in `src/schemas/audio.py` (`AudioFormat`):
- **Sample Rates:** `8000`, `16000`, `22050`, `24000`, `32000`, `44100`, `48000`, `96000` Hz (Recommended default: `16000` Hz).
- **Channels:** `1` (Mono) or `2` (Stereo).
- **Bit Depth / Encoding:** 16-bit linear PCM (`sample_width=2`, `pcm_s16le`).
- To list available devices in Python:
  ```python
  from src.audio.device import MockAudioDevice
  device = MockAudioDevice()
  for info in device.list_devices():
      print(info.device_id, info.name, info.sample_rate)
  ```

---

## 2. Common Symptoms and Step-by-Step Fixes

### A. Microphone Not Detected (`NO_DEVICE_AVAILABLE`, `NO_DEVICE_SELECTED`)

#### Symptoms:
- Calling `pipeline.start()` raises `AudioError(code="NO_DEVICE_AVAILABLE")` or `AudioError(code="NO_DEVICE_SELECTED")`.
- `pipeline.device.list_devices()` returns an empty list `[]`.

#### Root Causes:
1. In mock mode, the mock device catalog was initialized with an empty list (`MockAudioDevice(devices=[])`).
2. In production hardware mode, no physical input device or ALSA/WASAPI recording endpoint was recognized by the audio driver.

#### Step-by-Step Resolution:
1. **Mock Mode (Testing):**
   ```python
   from src.audio.device import MockAudioDevice
   device = MockAudioDevice()  # Defaults to 3 standard mock devices
   device.select_device("mock-mic-default")
   ```
2. **Production Hardware:**
   - Verify that your OS detects the microphone (Windows: Settings > Sound > Input; Linux: `arecord -l`).
   - Check if the audio driver or USB cable is loose.
   - Ensure the user account has access to the `/dev/snd` device group on Linux.

---

### B. Permission Denied (`PERMISSION_DENIED`)

#### Symptoms:
- Calling `start()` fails with `AudioError: [PERMISSION_DENIED] Cannot start audio: Permission state is DENIED. Must be GRANTED.`
- The capture indicator remains in `STOPPED` state and never turns to `RECORDING`.

#### Root Causes:
1. Operating system microphone permission is toggled off for Python or the application.
2. In mock mode, the device's initial permission was set to `AudioPermissionState.DENIED` or `UNKNOWN`.

#### Step-by-Step Resolution:
1. **Explicit Permission Request:**
   Always invoke `device.request_permission()` before attempting `pipeline.start()`:
   ```python
   perm = pipeline.request_permission()
   if perm != AudioPermissionState.GRANTED:
       print("Permission denied by user or OS policy.")
   ```
2. **Mock Mode:**
   ```python
   device.set_permission_state(AudioPermissionState.GRANTED)
   ```
3. **Operating System Settings:**
   - **Windows:** Go to *Settings > Privacy & Security > Microphone*, ensure "Microphone access" and "Let desktop apps access your microphone" are **ON**.
   - **macOS:** Go to *System Settings > Privacy & Security > Microphone*, enable terminal / Python access.

---

### C. Device Unavailable or Disconnected Mid-Stream (`DEVICE_UNAVAILABLE`, `DEVICE_LOST`)

#### Symptoms:
- Audio capture halts unexpectedly mid-utterance.
- Pipeline state transitions to `ERROR`.
- Capture indicator transitions to `STOPPED`.
- An `AudioEvent` of type `DEVICE_LOST` is emitted.

#### Root Causes:
1. USB microphone was unplugged, wireless headset ran out of battery, or audio daemon crashed.
2. The mock device simulated disconnection via `device.disconnect()`.

#### Expected Recovery Behaviour:
1. The pipeline automatically closes the active speech segment safely by emitting a `SPEECH_END` event to prevent truncated hypothesis hangs.
2. The pipeline transitions to `ERROR` state, ensuring the UI indicator updates to `STOPPED`.
3. To recover, reconnect the device:
   ```python
   # Reconnection workflow
   success = pipeline.reconnect_device(resume_capture=True)
   if success:
       print("Device reconnected; capture resumed.")
   else:
       print("Reconnection failed; device still unreachable.")
   ```

---

### D. Reconnection Failures (`DEVICE_RECONNECT_FAILED`)

#### Symptoms:
- Calling `pipeline.reconnect_device()` returns `False`.
- Pipeline remains in `ERROR` state.

#### Root Causes:
1. The physical hardware remains unplugged or disconnected.
2. The session was previously cancelled. **Invariant:** A cancelled session (`is_cancelled=True`) strictly rejects reconnection to prevent phantom session revivals.

#### Step-by-Step Resolution:
1. Check if the session was cancelled:
   ```python
   if pipeline.is_cancelled:
       print("Cannot reconnect a cancelled session. Create a new audio session instead.")
   ```
2. If the session is healthy, verify the target device ID:
   ```python
   device_id = pipeline.device.selected_device.device_id
   pipeline.reconnect_device(device_id=device_id, resume_capture=True)
   ```

---

### E. Audio Input Not Received or Unexpected Silence

#### Symptoms:
- Pipeline is in `RUNNING` state, but only `SILENCE` events are emitted.
- No `SPEECH_START` event is emitted when the user speaks.

#### Root Causes:
1. Input volume is muted or too low.
2. VAD energy threshold is set too high for the ambient environment.
3. Audio data contains corrupt or zero-filled PCM frames.

#### Step-by-Step Resolution:
1. **Inspect VAD Configuration:**
   Check the `VADConfig` parameters configured on the pipeline:
   ```python
   print(pipeline.vad.config)
   # Default settings:
   # energy_threshold: 0.015 - 0.02
   # speech_probability_threshold: 0.4
   # min_speech_duration_ms: 40.0 ms
   ```
2. **Lower Energy Threshold for Soft Speech:**
   ```python
   pipeline.vad.config.energy_threshold = 0.010
   ```
3. **Verify Chunk Audio Payload:**
   Verify that chunk byte lengths match the format frame size (`channels * sample_width`):
   ```python
   assert len(chunk.data) == chunk.format.frame_size * chunk.num_samples
   ```

### E2. Incorrect VAD Detection (False Speech Triggers or Missed Speech)

#### Symptoms:
- Short clicks, keystrokes, or fan spikes falsely trigger `SPEECH_START`.
- Or real speech cuts off prematurely during short pauses between words.

#### Root Causes:
1. `min_speech_duration_ms` is too short (lets brief noise bursts trigger onset).
2. `min_silence_duration_ms` is too short (ends speech segment too early) or too long (delays `SPEECH_END`).
3. `speech_probability_threshold` or `energy_threshold` does not match input microphone gain.

#### Step-by-Step Resolution:
1. Increase `min_speech_duration_ms` (for example to `40.0` ms) to filter out single-frame transient clicks.
2. Adjust `min_silence_duration_ms` (recommended `60.0`–`300.0` ms) so brief pauses do not split a sentence.
3. Verify behavior against deterministic noise bursts using `create_noise_burst_fixture()` in `src/audio/fixtures.py`.

---

### F. Buffer Overflow and Dropped Chunks (`DROPPED`)

#### Symptoms:
- `pipeline.buffer_metrics.total_dropped` is greater than 0.
- Warning logs indicate buffer capacity reached.

#### Root Causes:
1. Downstream consumer (VAD or STT) is executing slower than real-time chunk arrival.
2. Buffer capacity is configured too small for high-latency bursts.

#### Step-by-Step Resolution:
1. **Verify Latency Profiling:**
   Run `python -m src.audio.profiler`. Verify that chunk processing takes < 1 ms (budget is 20 ms).
2. **Increase Ring Buffer Capacity:**
   Increase `buffer_capacity` when initializing the pipeline (default is 20 chunks / 400 ms):
   ```python
   pipeline = AudioPipeline(buffer_capacity=100)  # 2.0 seconds of ring buffer headroom
   ```
3. **Enable Drop Telemetry:**
   Inspect `pipeline.buffer_metrics.to_dict()` to measure overflow dynamics:
   ```python
   metrics = pipeline.buffer_metrics.to_dict()
   print(f"Total Received: {metrics['total_received']}, Dropped: {metrics['total_dropped']}")
   ```

---

### G. Transcription Bridge Not Receiving Audio

#### Symptoms:
- Speech start and end events are emitted, but no transcript is produced.

#### Root Causes:
1. `AudioTranscriptionBridge` is not attached to the `AudioPipeline`.
2. Segment speech chunks were rejected by STT adapter deduplication.

#### Step-by-Step Resolution:
1. Ensure the bridge is attached with `auto_feed=True`:
   ```python
   bridge = AudioTranscriptionBridge(pipeline=pipeline, transcriber=transcriber, auto_feed=True)
   ```
2. In custom loops, manually forward events:
   ```python
   for evt in pipeline.poll_events():
       bridge.feed_audio_event(evt)
   ```
3. Check accumulated transcript segments:
   ```python
   segments = bridge.accumulator.get_final_segments()
   print("Final segments:", segments)
   ```

---

## 3. Standard Error Codes Reference

All exceptions raised by the audio subsystem conform to `AudioError` with machine-readable codes:

| Error Code | HTTP Status | Description | Action Required |
| :--- | :--- | :--- | :--- |
| `NO_DEVICE_AVAILABLE` | 404 Not Found | Zero input devices found on system. | Connect a microphone or configure mock device. |
| `NO_DEVICE_SELECTED` | 400 Bad Request | Device was not selected prior to open. | Call `select_device(device_id)`. |
| `PERMISSION_DENIED` | 403 Forbidden | User or OS denied microphone access. | Request permission via `request_permission()`. |
| `DEVICE_NOT_OPEN` | 400 Bad Request | Read chunk attempted before device open. | Call `device.open()` or `pipeline.start()`. |
| `DEVICE_UNAVAILABLE` | 503 Service Unavail | Physical device disconnected mid-capture. | Call `reconnect_device()` or replace hardware. |
| `DEVICE_RECONNECT_FAILED` | 503 Service Unavail | Persistent reconnection error. | Check cable/driver; verify session not cancelled. |
| `INVALID_LIFECYCLE_STATE` | 409 Conflict | Illegal state transition attempted. | Review lifecycle state machine (`RUNNING`/`PAUSED`). |
| `CORRUPT_CHUNK_DATA` | 422 Unprocessable | PCM payload not aligned to frame size. | Verify `len(data) % frame_size == 0`. |
| `EMPTY_CHUNK_DATA` | 422 Unprocessable | Byte array payload was empty (`b''`). | Supply valid PCM bytes. |

---

## 4. How to Run Diagnostic Tests

Execute the automated diagnostic test suites to verify subsystem health:

```powershell
# 1. Device adapter & permission tests (19 tests)
python -m unittest tests/test_audio_device.py -v

# 2. Lifecycle state machine tests (17 tests)
python -m unittest tests/test_audio_lifecycle.py -v

# 3. Capture indicator & API routes tests (9 tests)
python -m unittest tests/test_capture_indicator.py -v

# 4. Device failure stress tests (10 scenarios)
python -m unittest tests/test_device_failure_stress.py -v

# 5. Long-session stress tests (3 tests)
python -m unittest tests/test_long_session_stress.py -v

# 6. Reusable regression fixtures tests (12 fixtures)
python -m unittest tests/test_regression_fixtures.py -v

# 7. Privacy no-disk-write verification (4 tests)
python -m unittest tests/test_privacy_no_disk_write.py -v
```
