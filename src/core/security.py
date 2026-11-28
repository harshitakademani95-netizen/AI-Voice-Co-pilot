"""Security and sensitive data sanitization/redaction utilities."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple, Union

# Sensitive dictionary key patterns to redact
SENSITIVE_KEY_PATTERNS = re.compile(
    r"(token|secret|password|key|auth|credential|jwt|bearer|private|cookie)",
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
    r"\bsk-[A-Za-z0-9]{20,}\b",
    re.IGNORECASE,
)

ASSIGNMENT_PATTERN = re.compile(
    r"\b((?:password|secret|api_key|access_token|auth_token|client_secret|token)\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
    re.IGNORECASE,
)

# Ordered string patterns for recursive dictionary/string redaction
SENSITIVE_STRING_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (BEARER_PATTERN, "Bearer [REDACTED]"),
    (OPENAI_KEY_PATTERN, "sk-[REDACTED]"),
    (JWT_PATTERN, "[REDACTED_SECRET]"),
    (PRIVATE_KEY_PATTERN, "[REDACTED_SECRET]"),
    (ASSIGNMENT_PATTERN, r"\1[REDACTED]"),
]


def redact_sensitive_text(text: Optional[str]) -> str:
    """
    Deterministically redacts sensitive PII, credentials, tokens, and secrets from text.
    Preserves ordinary non-sensitive technical information and code syntax.

    Placeholders:
    - Emails: [REDACTED_EMAIL]
    - Phone Numbers: [REDACTED_PHONE]
    - Bearer Tokens: Bearer [REDACTED]
    - API Keys / Private Keys / JWTs: [REDACTED_SECRET]
    - Credentials Assignments: <field>=[REDACTED]
    """
    if not text:
        return ""

    result = text

    # 1. Private keys
    result = PRIVATE_KEY_PATTERN.sub("[REDACTED_SECRET]", result)

    # 2. Bearer tokens
    result = BEARER_PATTERN.sub("Bearer [REDACTED]", result)

    # 3. JWT tokens
    result = JWT_PATTERN.sub("[REDACTED_SECRET]", result)

    # 4. Standard API keys (sk-...)
    result = OPENAI_KEY_PATTERN.sub("sk-[REDACTED]", result)

    # 5. Sensitive assignments (password=..., api_key=...)
    result = ASSIGNMENT_PATTERN.sub(r"\1[REDACTED]", result)

    # 6. Emails
    result = EMAIL_PATTERN.sub("[REDACTED_EMAIL]", result)

    # 7. Phone numbers
    result = PHONE_PATTERN.sub("[REDACTED_PHONE]", result)

    return result


def redact_sensitive_data(data: Any) -> Any:
    """
    Recursively redacts sensitive keys and values from dictionaries, lists, or strings.
    Maintains backward compatibility with core error envelopes while applying enhanced
    string redaction.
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

    if isinstance(data, str):
        result = data
        for pattern, replacement in SENSITIVE_STRING_PATTERNS:
            result = pattern.sub(replacement, result)
        # Also redact raw emails and phones if present in string messages
        result = EMAIL_PATTERN.sub("[REDACTED_EMAIL]", result)
        result = PHONE_PATTERN.sub("[REDACTED_PHONE]", result)
        return result

    return data

