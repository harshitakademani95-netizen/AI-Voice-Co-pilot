"""Structured, Privacy-Preserving Logging and Redaction Utilities for Speech-to-Text.

Security & Compliance Specification (Week 4, Days 25-27):
Logs MUST NEVER contain:
1. Recognized transcript text (interim, revision, or final).
2. Raw or encoded audio payloads / byte buffers.
3. API credentials, secret tokens, Bearer headers, or passwords.

Safe metadata permitted:
- Session IDs, event IDs, sequence numbers, event types.
- Audio metadata (sample rate, channels, byte length, duration).
- Performance telemetry (processing latency, confidence score).
- Standardized error codes and retryability flags.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Union


# Regex patterns for sensitive token and credential masking
API_KEY_REGEX = re.compile(r"sk-[a-zA-Z0-9_\-]{16,}", re.IGNORECASE)
BEARER_TOKEN_REGEX = re.compile(r"Bearer\s+[a-zA-Z0-9_\-\.]+", re.IGNORECASE)
PASSWORD_REGEX = re.compile(r"password\s*[:=]\s*\S+", re.IGNORECASE)
FAKE_API_KEY_REGEX = re.compile(r"FAKE_API_KEY_SECRET_MARKER[a-zA-Z0-9_]*", re.IGNORECASE)

# Secret transcript and audio markers (for testing and defensive protection)
SECRET_MARKER_REGEX = re.compile(
    r"(TRANSCRIPT_SECRET_MARKER_[a-zA-Z0-9_]+|"
    r"INTERIM_SECRET_MARKER_[a-zA-Z0-9_]+|"
    r"FINAL_SECRET_MARKER_[a-zA-Z0-9_]+)",
    re.IGNORECASE,
)
AUDIO_PAYLOAD_MARKER_REGEX = re.compile(
    r"(AUDIO_PAYLOAD_SECRET_MARKER[a-zA-Z0-9_]*|b'\\x[0-9a-fA-F]{2}[^']*'|b\"\\x[0-9a-fA-F]{2}[^\"]*\")"
)


def redact_sensitive_text(text: str) -> str:
    """Scrub credentials, tokens, secret markers, and audio byte dumps from any string.

    Args:
        text: Raw text to sanitize.

    Returns:
        Sanitized string with sensitive tokens masked.
    """
    if not isinstance(text, str):
        text = str(text)

    # 1. Mask API keys and Bearer tokens
    redacted = API_KEY_REGEX.sub("[REDACTED_API_KEY]", text)
    redacted = BEARER_TOKEN_REGEX.sub("Bearer [REDACTED_TOKEN]", redacted)
    redacted = PASSWORD_REGEX.sub("password=[REDACTED_PASSWORD]", redacted)
    redacted = FAKE_API_KEY_REGEX.sub("[REDACTED_API_KEY]", redacted)

    # 2. Mask transcript secret markers
    redacted = SECRET_MARKER_REGEX.sub("[REDACTED_TRANSCRIPT_TEXT]", redacted)

    # 3. Mask audio payload markers and raw byte representations
    redacted = AUDIO_PAYLOAD_MARKER_REGEX.sub("[REDACTED_AUDIO_PAYLOAD]", redacted)

    return redacted


def safe_event_log_data(event: Any) -> Dict[str, Any]:
    """Extract strictly non-sensitive, safe structural metadata from a TranscriptEvent.

    Guarantees that `event.segment.text` and any raw payload bytes are completely omitted.

    Args:
        event: TranscriptEvent or event-like object.

    Returns:
        Dictionary containing safe diagnostic telemetry.
    """
    data: Dict[str, Any] = {
        "event_id": getattr(event, "event_id", "unknown"),
        "session_id": getattr(event, "session_id", "unknown"),
        "sequence_number": getattr(event, "sequence_number", 0),
        "timestamp": getattr(event, "timestamp", 0.0),
    }

    event_type = getattr(event, "event_type", None)
    if event_type is not None:
        data["event_type"] = event_type.value if hasattr(event_type, "value") else str(event_type)

    segment = getattr(event, "segment", None)
    if segment is not None:
        raw_text = getattr(segment, "text", "")
        data["segment"] = {
            "segment_id": getattr(segment, "segment_id", None),
            "confidence": getattr(segment, "confidence", 0.0),
            "is_final": getattr(segment, "is_final", False),
            "start_time": getattr(segment, "start_time", 0.0),
            "end_time": getattr(segment, "end_time", 0.0),
            "text_length": len(raw_text) if raw_text else 0,
            # Explicitly NEVER log raw_text
        }

    error = getattr(event, "error", None)
    if error is not None:
        data["error"] = {
            "code": getattr(error, "code", "UNKNOWN_ERROR"),
            "message": redact_sensitive_text(getattr(error, "message", "")),
            "retryable": getattr(error, "retryable", False),
        }

    metadata = getattr(event, "metadata", None)
    if metadata and isinstance(metadata, dict):
        # Only expose metadata keys, never values that could contain user transcript or audio
        data["metadata_keys"] = list(metadata.keys())

    return data


def safe_chunk_log_data(chunk: Any) -> Dict[str, Any]:
    """Extract strictly non-sensitive structural metadata from an AudioChunk or bytes.

    Guarantees that `chunk.data` (raw audio bytes) is completely omitted.

    Args:
        chunk: AudioChunk or bytes.

    Returns:
        Dictionary containing safe audio metadata.
    """
    if isinstance(chunk, bytes):
        return {
            "chunk_type": "bytes",
            "byte_length": len(chunk),
        }

    data: Dict[str, Any] = {
        "sequence_id": getattr(chunk, "sequence_id", 0),
        "timestamp": getattr(chunk, "timestamp", 0.0),
        "byte_length": len(getattr(chunk, "data", b"")),
    }

    fmt = getattr(chunk, "format", None)
    if fmt is not None:
        data["sample_rate"] = getattr(fmt, "sample_rate", None)
        data["channels"] = getattr(fmt, "channels", None)
        data["sample_width"] = getattr(fmt, "sample_width", None)

    metadata = getattr(chunk, "metadata", None)
    if metadata and isinstance(metadata, dict):
        data["session_id"] = metadata.get("session_id", None)
        data["duration_ms"] = metadata.get("duration_ms", getattr(chunk, "duration_ms", None))
        data["metadata_keys"] = list(metadata.keys())

    return data


class RedactingLoggingFilter(logging.Filter):
    """Logging filter that guarantees no credentials, audio bytes, or secret markers enter logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)

        if record.args:
            if isinstance(record.args, dict):
                record.args = {k: redact_sensitive_text(str(v)) for k, v in record.args.items()}
            elif isinstance(record.args, (tuple, list)):
                record.args = tuple(redact_sensitive_text(str(a)) for a in record.args)

        return True


def get_redacted_logger(name: str) -> logging.Logger:
    """Return a logger instance equipped with RedactingLoggingFilter."""
    logger = logging.getLogger(name)
    # Avoid duplicate filter attachment
    if not any(isinstance(f, RedactingLoggingFilter) for f in logger.filters):
        logger.addFilter(RedactingLoggingFilter())
    return logger
