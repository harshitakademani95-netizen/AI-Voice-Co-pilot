# Week 4 Test Evidence & Verification Document (Days 22–30)

**Project:** Academia AI Voice Bot (`projects/sde-3-voicebot/`)  
**Team:** SDE 3  
**Workstream:** W1 — Audio & VAD Hardening  
**Date:** 2026-12-05  
**Author:** Harshita G Kademani  

---

## 1. Executive Summary

This document records empirical verification evidence for **Week 4 (Days 22–30) Audio & VAD Hardening**, executed directly against the canonical codebase on disk.

- **Total Full Pytest Suite:** `458 passed in 14.77s` (0 failures, 0 skipped)
- **New Week 4 Hardening Tests:** 46 tests (`tests/test_capture_indicator.py`: 10, `tests/test_audio_profiling.py`: 5, `tests/test_privacy_no_disk_write.py`: 4, `tests/test_long_session_stress.py`: 3, `tests/test_device_failure_stress.py`: 10, `tests/test_regression_fixtures.py`: 14)
- **Centralized Day 20 Validation Suite:** `13/13 Checks Passed (100.0%)`
- **End-to-End Audio Pipeline P99 Latency:** `0.3160 ms` (`316.0 µs`, **1.58%** of the `20.0 ms` real-time frame budget)
- **Privacy Verification:** `0` bytes / `0` audio files written to workspace or `%TEMP%`

---

## 2. Week 4 Automated Test Suites (46 Tests)

| Test Suite | File Path | Tests | Command | Observed Result |
| :--- | :--- | :---: | :--- | :---: |
| **Capture Indicator & API** | `tests/test_capture_indicator.py` | 10 | `python -m pytest tests/test_capture_indicator.py -v` | **PASS (10/10)** |
| **Performance & Memory Profiling** | `tests/test_audio_profiling.py` | 5 | `python -m pytest tests/test_audio_profiling.py -v` | **PASS (5/5)** |
| **Zero Disk-Write Privacy** | `tests/test_privacy_no_disk_write.py` | 4 | `python -m pytest tests/test_privacy_no_disk_write.py -v` | **PASS (4/4)** |
| **Long-Session Stress** | `tests/test_long_session_stress.py` | 3 | `python -m pytest tests/test_long_session_stress.py -v` | **PASS (3/3)** |
| **Device Failure Stress** | `tests/test_device_failure_stress.py` | 10 | `python -m pytest tests/test_device_failure_stress.py -v` | **PASS (10/10)** |
| **Regression Fixtures** | `tests/test_regression_fixtures.py` | 14 | `python -m pytest tests/test_regression_fixtures.py -v` | **PASS (14/14)** |

---

## 3. Measured Performance & Latency Profiling (`python -m src.audio.profiler`)

Measured using `time.perf_counter_ns` across `500–1,000` deterministic iterations following warmup (`16,000 Hz`, Mono, 16-bit PCM, `20.0 ms` chunks):

| Subsystem / Operation | Samples | Min (µs) | Mean (µs) | P50 (µs) | P95 (µs) | P99 (µs) | Max (µs) | P99 (ms) | Budget (< 20 ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Audio Chunk Processing Latency** | 1,000 | 48.3 | 81.9 | 72.9 | 154.6 | 263.3 | 951.2 | 0.2633 ms | **PASS** |
| **VAD Processing Latency** | 1,000 | 38.5 | 64.1 | 60.1 | 119.6 | 213.2 | 515.0 | 0.2132 ms | **PASS** |
| **Speech-Start Event Latency** | 500 | 75.6 | 100.2 | 81.4 | 183.5 | 340.9 | 619.1 | 0.3409 ms | **PASS** |
| **Speech-End Event Latency** | 500 | 55.3 | 74.1 | 62.7 | 133.0 | 175.4 | 217.3 | 0.1754 ms | **PASS** |
| **Transcription Handoff Latency (Mock)** | 500 | 0.9 | 1.0 | 1.0 | 1.1 | 1.4 | 1.8 | 0.0014 ms | **PASS** |
| **End-to-End Audio Pipeline Latency** | 500 | 51.2 | 91.2 | 81.1 | 161.3 | 316.0 | 2152.5 | 0.3160 ms | **PASS** |

---

## 4. Measured Memory Profiling & Leak Verification (`tracemalloc`)

| Workload Scenario | Total Chunks | Peak (KB) | Final Post-Cleanup (KB) | Net Delta (KB) | Bounded & Leak-Free |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Normal Audio Session (100 Chunks)** | 100 | 92.8 KB | 1.3 KB | 1.3 KB | **True (PASS)** |
| **Extended Audio Session (2,500 Chunks)** | 2,500 | 99.2 KB | 1.3 KB | 1.3 KB | **True (PASS)** |
| **Cancellation Resource Cleanup (200 Chunks)** | 200 | 95.9 KB | 1.2 KB | 1.2 KB | **True (PASS)** |
| **Reconnection Leak Check (10 Cycles)** | 100 | 78.3 KB | 1.2 KB | 1.2 KB | **True (PASS)** |
| **Repeated Sessions Leak Check (20 Sessions)** | 400 | 54.5 KB | 1.1 KB | 1.1 KB | **True (PASS)** |

---

## 5. Privacy, Stress & Week 4 Demo Evidence

- **No-Disk-Write Privacy (`tests/test_privacy_no_disk_write.py`)**: 4/4 passing; verified 0 audio files written to workspace or OS temp dirs, `builtins.open` intercepted with 0 write violations, and `BoundedAudioBuffer._queue` verified as in-memory `collections.deque`.
- **Long-Session Stress (`tests/test_long_session_stress.py`)**: 3/3 passing; verified 2,500 chunks across 50 speech/silence cycles, 2,000-chunk `tracemalloc` stability, and burst backpressure drop accounting (`total_dropped == 25` on 40 total pushes to capacity-10 ring buffer).
- **Device-Failure Stress (`tests/test_device_failure_stress.py`)**: 10/10 passing across all 10 failure/reconnection/cancellation scenarios.
- **Week 4 CLI Demo (`python -m src.cli --week4`)**: Exit code `0`; verified Normal Scenario (`RECORDING` -> `SPEECH_START`/`SPEECH_END` -> mock STT transcript -> `STOPPED` + cleaned resources) and Failure Scenario (`DEVICE_LOST` -> `ERROR`/`STOPPED` -> valid reconnect recovery -> monotonic event sequence -> cancelled reconnect rejection -> cleaned resources).

---

## 6. Clean-Clone Setup & CI Verification

- **Clean-Clone Temporary Directory Verification**: Copied `projects/sde-3-voicebot/`, `pytest.ini`, and `requirements.txt` into a clean temp workspace (`%TEMP%/sde3_clean_verify`) and executed:
  - 46/46 Week 4 tests passed (`46 passed in 15.02s`)
  - 13/13 Day 20 validation points passed (`100.0%`)
  - `python -m src.cli --week4` passed (`NORMAL_SCENARIO: PASSED`, `FAILURE_SCENARIO: PASSED`)
- **CI Workflow**: Added `.github/workflows/ci.yml` executing full `pytest`, Week 4 regression/privacy/profiling/stress suites, `src.audio.validation`, `src.audio.profiler`, and `src.cli --week4`.

---

## 7. Known Limitations

1. **Deterministic Mock Device Mode**: Tests and demos use `MockAudioDevice` and synthetic PCM rather than OS audio hardware drivers (`sounddevice` / `pyaudio`).
2. **Frontend Vitest Execution**: Frontend `node_modules` is not pre-installed in this Python environment (`npm install && npm test` required to execute TypeScript/Vitest specs).
3. **Loopback Socket Sandbox Restriction**: `TestClient` / local server tests require loopback socket access (allowed outside restricted sandboxes and in GitHub Actions CI).
