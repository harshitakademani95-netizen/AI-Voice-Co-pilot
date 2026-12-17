"""Security, sensitive data sanitization/redaction, local authorization, and rate limiting utilities."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
import re
import threading
import time
import traceback
from typing import Any, Dict, List, Optional, Tuple, Union

from fastapi import Request

from src.config import settings
from src.core.errors import RateLimitExceededError, UnauthorizedError
logger = logging.getLogger("backend.security")

# Sensitive key names to redact (including credentials, audio, transcript, screen payloads)
SENSITIVE_KEY_PATTERNS = re.compile(
    r"(token|secret|password|key|auth|credential|jwt|bearer|private|cookie|audio|transcript|screen)",
    re.IGNORECASE,
)

# Standardized regex patterns for text redaction
EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

PHONE_PATTERN = re.compile(
    r"(?:(?:\+\d{1,3}[-.\s]?(?:\(\s*\d{2,4}\s*\)[-.\s]?|\d{2,4}[-.\s]?)?\d{3,4}[-.\s]?\d{3,4}\b)|(?:\(\s*\d{3}\s*\)[-.\s]?|\b\d{3}[-.\s])\d{3}[-.\s]?\d{4}\b)"
)

PRIVATE_KEY_PATTERN = re.compile(
    r"-----BEGIN (?:[A-Z ]+)?PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z ]+)?PRIVATE KEY-----",
    re.IGNORECASE,
)

JWT_PATTERN = re.compile(
    r"\beyJ[A-Za-z0-9-_]+\.eyJ[A-Za-z0-9-_]+\.[A-Za-z0-9-_]+\b"
)

BEARER_PATTERN = re.compile(
    r"Bearer\s+[A-Za-z0-9\-._~+/]+=*",
    re.IGNORECASE,
)

OPENAI_KEY_PATTERN = re.compile(
    r"\bsk-[A-Za-z0-9\-_]{20,}",
    re.IGNORECASE,
)

ASSIGNMENT_PATTERN = re.compile(
    r"\b((?:password|secret|api_key|deepgram_api_key|openai_api_key|anthropic_api_key|backend_api_key|access_token|refresh_token|auth_token|client_secret|token|credential)\s*[:=]\s*)(?!(?:Bearer|Basic)\s|sk-|\[REDACTED)(?:\"[^\"]*\"|'[^']*'|[^\s,;'\"\\}]+)",
    re.IGNORECASE,
)

# Sensitive string patterns (credentials, authorization headers, tokens, and data payloads)
SENSITIVE_STRING_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (PRIVATE_KEY_PATTERN, "[REDACTED_SECRET]"),
    (BEARER_PATTERN, "Bearer [REDACTED]"),
    (re.compile(r"Basic\s+[A-Za-z0-9+/=]{8,}", re.IGNORECASE), "Basic [REDACTED]"),
    (JWT_PATTERN, "[REDACTED_SECRET]"),
    (OPENAI_KEY_PATTERN, "sk-[REDACTED]"),
    (re.compile(r"(Authorization\s*[:=]\s*['\"]?)(?!(?:Bearer|Basic)\s|\[REDACTED)[^\s,'\"\\}]+(['\"]?)", re.IGNORECASE), r"\1[REDACTED]\2"),
    (re.compile(r"(X-API-Key\s*[:=]\s*['\"]?)(?!sk-|\[REDACTED)[^\s,'\"\\}]+(['\"]?)", re.IGNORECASE), r"\1[REDACTED]\2"),
    (ASSIGNMENT_PATTERN, r"\1[REDACTED]"),
    (re.compile(r"data:(?:audio|image|video)/[^;]+;base64,[A-Za-z0-9+/=]{10,}", re.IGNORECASE), "data:[REDACTED_PAYLOAD]"),
    (re.compile(r"(\"?(?:audio|screen|screenshot|transcript)[a-zA-Z0-9_]*\"?\s*[:=]\s*['\"])[^\n'\"\\]+(['\"])", re.IGNORECASE), r"\1[REDACTED]\2"),
]


def _redact_embedded_json(text: str) -> str:
    """Finds and redacts embedded JSON objects or arrays inside a larger log string."""
    idx = text.find("{")
    if idx == -1:
        return text
    prefix = text[:idx]
    candidate = text[idx:].strip()
    if candidate.endswith("}"):
        try:
            parsed = json.loads(candidate)
            return prefix + json.dumps(redact_sensitive_data(parsed))
        except Exception:
            pass
    return text


def redact_sensitive_text(text: Optional[str]) -> str:
    """
    Deterministically redacts sensitive PII, credentials, tokens, and secrets from text.
    Preserves ordinary non-sensitive technical information and code syntax.
    """
    if not text:
        return ""

    result = _redact_embedded_json(text)
    for pattern, replacement in SENSITIVE_STRING_PATTERNS:
        result = pattern.sub(replacement, result)
    result = EMAIL_PATTERN.sub("[REDACTED_EMAIL]", result)
    result = PHONE_PATTERN.sub("[REDACTED_PHONE]", result)
    return result


def redact_sensitive_data(data: Any) -> Any:
    """Recursively redacts sensitive keys and values from dictionaries, lists, or strings.
    
    Guarantees that credentials, authorization headers, tokens, audio, transcript,
    and screen payloads are scrubbed from log and telemetry outputs.
    """
    if data is None:
        return None

    if isinstance(data, dict):
        sanitized: Dict[str, Any] = {}
        for key, value in data.items():
            if SENSITIVE_KEY_PATTERNS.search(str(key)):
                sanitized[str(key)] = "[REDACTED]"
            else:
                sanitized[str(key)] = redact_sensitive_data(value)
        return sanitized

    if isinstance(data, list):
        return [redact_sensitive_data(item) for item in data]

    if isinstance(data, tuple):
        return tuple(redact_sensitive_data(item) for item in data)

    if isinstance(data, str):
        # Attempt JSON decoding for embedded structured payloads
        stripped = data.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (stripped.startswith("[") and stripped.endswith("]")):
            try:
                parsed = json.loads(stripped)
                redacted_obj = redact_sensitive_data(parsed)
                return json.dumps(redacted_obj)
            except Exception:
                pass

        result = _redact_embedded_json(data)
        for pattern, replacement in SENSITIVE_STRING_PATTERNS:
            result = pattern.sub(replacement, result)
        result = EMAIL_PATTERN.sub("[REDACTED_EMAIL]", result)
        result = PHONE_PATTERN.sub("[REDACTED_PHONE]", result)
        return result

    return data


# ============================================================================
# LOG REDACTION FILTER
# ============================================================================


def _redact_log_arg(value: Any) -> Any:
    """Recursively redact sensitive strings or dict fields inside log record args."""
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if isinstance(value, dict):
        return redact_sensitive_data(value)
    if isinstance(value, tuple):
        return tuple(_redact_log_arg(item) for item in value)
    if isinstance(value, list):
        return [_redact_log_arg(item) for item in value]
    return value


class RedactingLogFilter(logging.Filter):
    """
    Logging filter that redacts PII, tokens, keys, and credentials from
    log messages, formatting args, and formatted exception/traceback text.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted_msg = record.getMessage()
            record.msg = redact_sensitive_text(formatted_msg)
            record.args = None
        except Exception:
            if isinstance(record.msg, str):
                record.msg = redact_sensitive_text(record.msg)
            if record.args is not None:
                record.args = _redact_log_arg(record.args)

        if record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text)
        if record.exc_info and any(record.exc_info):
            try:
                raw_exc = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
                record.exc_text = redact_sensitive_text(raw_exc)
            except Exception:
                exc_type = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
                record.exc_text = f"{exc_type}: [REDACTED_EXCEPTION]"
            record.exc_info = None

        return True


def _attach_filter_to_logger_and_handlers(
    log: logging.Logger,
    filt: Optional[RedactingLogFilter] = None,
) -> RedactingLogFilter:
    """Attach RedactingLogFilter idempotently to a single logger and all its handlers."""
    chosen = filt
    for existing in log.filters:
        if isinstance(existing, RedactingLogFilter):
            chosen = existing
            break
    if chosen is None:
        chosen = RedactingLogFilter()
    if not any(isinstance(f, RedactingLogFilter) for f in log.filters):
        log.addFilter(chosen)

    for handler in log.handlers:
        if not any(isinstance(f, RedactingLogFilter) for f in handler.filters):
            handler.addFilter(chosen)
    return chosen


def install_redacting_log_filter(target_logger: Optional[logging.Logger] = None) -> RedactingLogFilter:
    """
    Idempotently attach RedactingLogFilter to the target logger and every handler on it.
    When target_logger is None, attaches to both the root logger (and its handlers) and
    'backend.middleware' (and its handlers) so propagated child logger records are redacted.
    """
    if target_logger is not None:
        return _attach_filter_to_logger_and_handlers(target_logger)

    root_filt = _attach_filter_to_logger_and_handlers(logging.getLogger())
    _attach_filter_to_logger_and_handlers(logging.getLogger("backend.middleware"), filt=root_filt)
    return root_filt


# ============================================================================
# LOCAL AUTHORIZATION BOUNDARY
# ============================================================================

LOCAL_HOSTS = {"127.0.0.1", "localhost", "testclient", "::1"}
DEFAULT_LOCAL_KEY = "dev-local-key"


def validate_local_authorization(request: Request) -> bool:
    """Validates that a request falls within the local authorization boundary.

    Rules:
    - If explicit 'X-API-Key' is provided:
      - Valid if it matches BACKEND_API_KEY or default local dev key.
      - If invalid, raises UnauthorizedError (HTTP 401).
    - If explicit 'Authorization: Bearer <token>' is provided:
      - Valid if token matches BACKEND_API_KEY or default local dev key.
      - If invalid, raises UnauthorizedError (HTTP 401).
    - If no auth headers are passed:
      - In mock/development mode (or originating from localhost/testclient), permitted.
      - In strict production mode without mock mode, requires valid key.
    """
    api_key_header = request.headers.get("X-API-Key")
    auth_header = request.headers.get("Authorization")

    expected_key = getattr(settings, "backend_api_key", None) or os.getenv("BACKEND_API_KEY", DEFAULT_LOCAL_KEY)

    # 1. Check explicit X-API-Key
    if api_key_header is not None:
        clean_key = api_key_header.strip()
        if clean_key in (expected_key, DEFAULT_LOCAL_KEY):
            return True
        raise UnauthorizedError(
            message="Invalid API Key provided for local authorization boundary.",
            details={"header": "X-API-Key"},
        )

    # 2. Check explicit Authorization header
    if auth_header is not None:
        clean_auth = auth_header.strip()
        if clean_auth.lower().startswith("bearer "):
            token = clean_auth[7:].strip()
            if token and token in (expected_key, DEFAULT_LOCAL_KEY):
                return True
        from src.core.auth import verify_authorization_header
        if verify_authorization_header(clean_auth) is not None:
            return True
        raise UnauthorizedError(
            message="Invalid or malformed Authorization header provided for local authorization boundary.",
            details={"header": "Authorization"},
        )

    # 3. Check client host boundary
    client_host = request.client.host if request.client else "testclient"
    if client_host in LOCAL_HOSTS or getattr(settings, "mock_mode", True):
        return True

    # 4. Strict rejection outside local boundary
    raise UnauthorizedError(
        message="Request falls outside local authorization boundary and lacks valid credentials.",
        details={"client_host": client_host},
    )


# ============================================================================
# CONFIGURABLE RATE LIMITER (SLIDING WINDOW)
# ============================================================================

class RateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self, default_limit: int = 120, default_window_sec: int = 60) -> None:
        self.default_limit = default_limit
        self.default_window_sec = default_window_sec
        self._requests: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def is_allowed(
        self,
        key: str,
        limit: Optional[int] = None,
        window_sec: Optional[int] = None,
    ) -> Tuple[bool, int, int]:
        """Checks if a request is permitted under rate limit.

        Returns:
            Tuple[is_allowed: bool, remaining_requests: int, retry_after_sec: int]
        """
        max_reqs = limit if limit is not None else self.default_limit
        window = window_sec if window_sec is not None else self.default_window_sec
        now = time.time()

        with self._lock:
            timestamps = self._requests.setdefault(key, [])
            # Evict timestamps outside the sliding window
            cutoff = now - window
            self._requests[key] = [t for t in timestamps if t > cutoff]
            current_count = len(self._requests[key])

            if current_count >= max_reqs:
                oldest = self._requests[key][0]
                retry_after = max(1, int(oldest + window - now))
                return False, 0, retry_after

            self._requests[key].append(now)
            remaining = max_reqs - (current_count + 1)
            return True, remaining, 0

    def reset(self) -> None:
        """Clears all rate limit tracking records."""
        with self._lock:
            self._requests.clear()


rate_limiter = RateLimiter(default_limit=120, default_window_sec=60)
