# Audio & VAD → Context Engine integration handoff

## Ownership and status

The Audio & VAD client calls `POST /api/v1/context` after a successful transcription. The endpoint is not implemented in this checkout. This document records the existing contract for the Context Engine team; it does not define a replacement contract or implement context processing.

## Existing contract sources

- `docs/api-contracts/context.md` specifies JSON at `/api/v1/context`.
- The request example contains `application`, `screen`, `user_query`, `session_id`, `active_window`, and `open_document`.
- The documented response example contains `context_id`, `relevant_context`, and `status`.
- `src/api/types.ts` currently exposes `ContextRequest` with `session_id`, `application`, and optional `window_title`, `visible_code`, `user_query`, and `screen_summary`. Its `ContextResponse` additionally expects `application`, `confidence_score`, and `timestamp`.
- The audio client sends only the already-known `session_id`, `application`, and transcribed `user_query`. It does not capture or send a screen image. This preserves the SDD privacy boundary and does not imply screen permission.

## Contract decision needed from Context Engine owners

The repository sources disagree on exact field names and response shape. Audio & VAD will continue to pass the existing typed `ContextRequest` through unchanged and will treat the documented endpoint as an external dependency. Before live orchestration can pass, Context Engine owners need to confirm the canonical request/response schema and implement the endpoint. Audio & VAD should then update only its adapter/types to that confirmed contract.

## Handoff sequence

1. Audio & VAD sends the final transcript as `user_query` with the backend-issued `session_id` and current `application`.
2. Context Engine validates session and context permissions, processes available context, and returns its agreed context identifier/result.
3. The AI request uses the returned context identifier with the same backend-issued `session_id`.

No live Context Engine result can be verified until the owning team provides the endpoint and confirms the schema.
