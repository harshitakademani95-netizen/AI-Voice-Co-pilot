# AI Voice Co-Pilot - Known Limitations & Operational Boundaries

This document outlines the known architectural and operational boundaries of the Week 4 backend release.

---

## 1. State Persistence & Single-Node Topology

- **In-Memory Repository:** The session, event, and approval repositories (`InMemorySessionRepository`, `InMemoryApprovalRepository`) reside entirely in process memory.
- **Process Lifetime:** Restarting the FastAPI/Uvicorn process resets active sessions and event history. For persistent multi-instance clustering across machines, a distributed backing store (such as Redis or PostgreSQL) can be swapped in by implementing the repository interface.
- **Node Affinity:** SSE reconnects via `Last-Event-ID` require sticky sessions / connection affinity to the same process instance where the session was created.

---

## 2. Speech-to-Text (STT) Providers

- **Mock Provider (Default):** Runs with `DeterministicFakeTranscriber` requiring zero external cloud credentials, providing deterministic transcripts for unit tests and local demonstrations.
- **Deepgram Provider:** When configured with `STT_PROVIDER=deepgram`, requires a valid `DEEPGRAM_API_KEY` and outbound internet connectivity to Deepgram's WebSocket endpoint. If network access is blocked (e.g. in offline environments or restrictive sandboxes), the circuit breaker safely transitions to `OPEN` and returns HTTP 503.

---

## 3. Audio Ingestion Boundaries

- **Payload Size Limits:** Incoming audio payloads are bounded by `MAX_AUDIO_BYTES` (default 1,000,000 bytes ~ 1MB) and `MAX_CHUNKS_PER_REQUEST` (default 500 chunks) to protect server memory and prevent denial-of-service.
- **Supported Encodings:** Validated against `LINEAR16` (16kHz PCM 16-bit mono), `pcm_s16le`, `pcm_u8`, and `pcm_s32le`. Compressed container formats (e.g., MP3, OGG, WebM) require decoding to PCM before submission to the chunker gateway.

---

## 4. Human-in-the-Loop Tool Execution Sandbox

- **Simulated Operations:** For security in development and evaluation environments, sensitive file modifications (Category C/D actions such as `move_files` or `controlled_file_ops`) run in safe sandboxed execution mode with audit tracking rather than issuing destructive file deletions to the host OS.
- **Approval Expiry:** Pending approvals have an enforced TTL (`ttl_seconds`, default 300s). Once expired, approval tokens cannot be used and will return HTTP 403.

---

## 5. Streaming & Connection Limits

- **Client Disconnections:** When an SSE client disconnects, `request.is_disconnected()` terminates the streaming generator cleanly and unsubscribes the queue.
- **Idle Timeouts:** Streaming connections enforce an idle timeout (`STREAM_TIMEOUT_SECONDS`, default 30s) unless active traffic is present, preventing leaked zombie connections on abandoned sockets.
