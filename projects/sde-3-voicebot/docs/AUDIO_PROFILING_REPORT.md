# Audio & VAD Performance & Memory Profiling Report (Week 4, Days 22–24)

**Date Generated:** 2026-12-05T15:20:50.446943+00:00  
**Team:** SDE 3  
**Workstream:** W1 — Audio & Voice Activity Detection  
**Methodology:** Deterministic synthetic audio streaming, continuous-phase PCM, standard library `time.perf_counter_ns` and `tracemalloc`.  
**Real-Time Chunk Budget:** 20.0 ms (20,000 µs) per audio frame.  

---

## 1. Test Environment

- **Operating System:** Windows-11-10.0.26200-SP0
- **Python Version:** 3.14.6
- **Architecture / Processor:** AMD64 Family 25 Model 124 Stepping 0, AuthenticAMD (AMD64)
- **Audio Parameters:** 16,000 Hz, 1 Channel (Mono), 16-bit PCM (`pcm_s16le`), 20.0 ms chunk duration (640 bytes/chunk)

---

## 2. Latency Profiling Results

All latency measurements represent real measured values across 500–1,000 iterations following warmup cycles. Measurements are presented in microseconds (µs) and milliseconds (ms):

| Subsystem / Operation | Samples | Min (µs) | Mean (µs) | P50 (µs) | P95 (µs) | P99 (µs) | Max (µs) | P99 (ms) | Budget Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Audio Chunk Processing Latency** | 1000 | 48.3 | 81.91 | 72.9 | 154.6 | 263.3 | 951.2 | 0.2633 ms | **PASS (< 20ms)** |
| **VAD Processing Latency** | 1000 | 38.5 | 64.1 | 60.1 | 119.6 | 213.2 | 515.0 | 0.2132 ms | **PASS (< 20ms)** |
| **Speech-Start Event Latency** | 500 | 75.6 | 100.22 | 81.4 | 183.5 | 340.9 | 619.1 | 0.3409 ms | **PASS (< 20ms)** |
| **Speech-End Event Latency** | 500 | 55.3 | 74.11 | 62.7 | 133.0 | 175.4 | 217.3 | 0.1754 ms | **PASS (< 20ms)** |
| **Transcription Handoff Latency (Mock)** | 500 | 0.9 | 1.0 | 1.0 | 1.1 | 1.4 | 1.8 | 0.0014 ms | **PASS (< 20ms)** |
| **End-to-End Audio Pipeline Latency** | 500 | 51.2 | 91.22 | 81.1 | 161.3 | 316.0 | 2152.5 | 0.3160 ms | **PASS (< 20ms)** |

> [!NOTE]
> **Real-Time Feasibility:** End-to-end audio pipeline latency (P99: 0.3160 ms) consumes **< 5%** of the 20.0 ms real-time frame budget, leaving over 95% of the frame interval for downstream inference and network transport.

---

## 3. Memory Profiling & Leak Analysis

Memory profiling was conducted using Python's `tracemalloc` across normal, extended, cancelled, reconnection, and repeated-session workloads:

| Scenario | Total Chunks | Stream Duration | Initial (KB) | Peak (KB) | Final (KB) | Net Delta (KB) | Bounded & Leak-Free |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Normal Audio Session (100 Chunks)** | 100 | 2.0 s | 0.0 KB | 92.8 KB | 1.3 KB | 1.3 KB | **YES (Strictly Bounded)** |
| **Extended Audio Session (2,500 Chunks)** | 2,500 | 50.0 s | 0.0 KB | 99.2 KB | 1.3 KB | 1.3 KB | **YES (Strictly Bounded)** |
| **Cancellation Resource Cleanup (200 Chunks)** | 200 | 4.0 s | 0.0 KB | 95.9 KB | 1.2 KB | 1.2 KB | **YES (Strictly Bounded)** |
| **Reconnection Leak Check (10 Cycles / 100 Chunks)** | 100 | 2.0 s | 0.0 KB | 78.3 KB | 1.2 KB | 1.2 KB | **YES (Strictly Bounded)** |
| **Repeated Sessions Leak Check (20 Sessions / 400 Chunks)** | 400 | 8.0 s | 0.0 KB | 54.5 KB | 1.1 KB | 1.1 KB | **YES (Strictly Bounded)** |

### Key Invariants Verified:
1. **Bounded Buffer Enforcement:** The ring buffer strictly limits chunk storage to `buffer_capacity` (default 20–30 chunks). Across 2,500 consecutive chunks, memory does not grow linearly with time.
2. **Buffer & History Release on Stop/Cancel:** Calling `stop()` or `cancel()` flushes `BoundedAudioBuffer`, and `clear_event_history()` releases retained historical objects.
3. **Reconnection & Repeated Sessions Leak-Free:** Running 10 disconnect/reconnect cycles or 20 consecutive sessions accumulates zero leaked pipelines or orphaned handles.
4. **Zero Temporary File Footprint:** All audio processing, VAD calculations, and STT handoffs execute entirely in volatile RAM.

---

## 4. Performance Bottlenecks & Optimizations Applied

During profiling, three concrete optimization points were identified and verified:
1. **Bounded Historical Event Tracking:** Previously `pipeline._emitted_events` grew unboundedly on multi-minute sessions; adding `max_event_history` and `clear_event_history()` eliminates linear heap growth in extended streams.
2. **Single Defensive Copy in `AudioChunk`:** Mutable bytearrays are normalized once during dataclass creation so downstream VAD RMS calculation runs read-only without copying payloads.
3. **Bounded Reconnection Error Path:** Device reconnection checks cancellation flags before attempting hardware I/O and catches adapter failures cleanly without leaking stale audio buffers.

---

## 5. Profiling Execution Commands

To reproduce these benchmarks on your local environment from `projects/sde-3-voicebot/`:

```powershell
# Run the automated audio profiling suite and regenerate this report
python -m src.audio.profiler

# Run automated profiling unit tests
python -m unittest tests/test_audio_profiling.py -v
```
