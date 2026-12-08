"""Typed Error Envelope model definitions and OpenAPI example fixtures."""
from typing import Any, Dict, Optional
from pydantic import BaseModel, ConfigDict, Field


class ErrorPayload(BaseModel):
    """The typed error envelope adhering to the W5 workstream specification
    and the API interface contracts.
    
    Fields required:
    - code: Machine-readable error code (e.g. INVALID_REQUEST, NOT_FOUND)
    - message_safe_for_user: Sanitized error description safe to display to users
    - message: Backward-compatible alias matching standard contract
    - retryable: Boolean flag indicating if client can retry
    - correlation_id: Distributed correlation identifier
    - request_id: Unique request identifier
    - details_redacted: Sanitized extra details exposing no secrets or internals
    """
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "code": "SESSION_NOT_FOUND",
                    "message": "Session 'session-1234' not found.",
                    "message_safe_for_user": "Session 'session-1234' not found.",
                    "retryable": False,
                    "correlation_id": "corr-404-example",
                    "request_id": "req-404-example",
                    "details_redacted": {"session_id": "session-1234"},
                }
            ]
        }
    )

    code: str = Field(..., description="Machine-readable error code")
    message: str = Field(..., description="General user-facing message")
    message_safe_for_user: str = Field(..., description="Guaranteed safe message with zero internal details")
    retryable: bool = Field(default=False, description="Whether the operation is retryable")
    correlation_id: str = Field(..., description="Correlation ID for request tracing")
    request_id: Optional[str] = Field(default=None, description="Request ID associated with error")
    details_redacted: Optional[Any] = Field(default=None, description="Redacted contextual details safe for clients")


class ErrorResponse(BaseModel):
    """Top-level error response envelope."""
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "error": {
                        "code": "SESSION_NOT_FOUND",
                        "message": "Session 'session-1234' not found.",
                        "message_safe_for_user": "Session 'session-1234' not found.",
                        "retryable": False,
                        "correlation_id": "corr-404-example",
                        "request_id": "req-404-example",
                        "details_redacted": {"session_id": "session-1234"},
                    }
                }
            ]
        }
    )

    error: ErrorPayload


# ---------------------------------------------------------------------------
# Reusable OpenAPI Error Response Example Payloads
# ---------------------------------------------------------------------------

EXAMPLE_ERROR_400 = {
    "error": {
        "code": "BAD_REQUEST",
        "message": "Malformed request syntax or invalid parameters.",
        "message_safe_for_user": "Malformed request syntax or invalid parameters.",
        "retryable": False,
        "correlation_id": "corr-400-example",
        "request_id": "req-400-example",
        "details_redacted": None,
    }
}

EXAMPLE_ERROR_401 = {
    "error": {
        "code": "UNAUTHORIZED",
        "message": "Invalid API Key provided for local authorization boundary.",
        "message_safe_for_user": "Invalid API Key provided for local authorization boundary.",
        "retryable": False,
        "correlation_id": "corr-401-example",
        "request_id": "req-401-example",
        "details_redacted": {"header": "X-API-Key"},
    }
}

EXAMPLE_ERROR_403 = {
    "error": {
        "code": "FORBIDDEN",
        "message": "Action requires explicit human-in-the-loop approval or access is denied.",
        "message_safe_for_user": "Action requires explicit human-in-the-loop approval or access is denied.",
        "retryable": False,
        "correlation_id": "corr-403-example",
        "request_id": "req-403-example",
        "details_redacted": {"reason": "Approval token required or expired"},
    }
}

EXAMPLE_ERROR_404 = {
    "error": {
        "code": "SESSION_NOT_FOUND",
        "message": "Session 'session-1234' not found.",
        "message_safe_for_user": "Session 'session-1234' not found.",
        "retryable": False,
        "correlation_id": "corr-404-example",
        "request_id": "req-404-example",
        "details_redacted": {"session_id": "session-1234"},
    }
}

EXAMPLE_ERROR_409 = {
    "error": {
        "code": "INVALID_STATE_TRANSITION",
        "message": "Cannot transition session from 'created' to 'created'.",
        "message_safe_for_user": "Cannot transition session from 'created' to 'created'.",
        "retryable": False,
        "correlation_id": "corr-409-example",
        "request_id": "req-409-example",
        "details_redacted": {"current_state": "created", "target_state": "created"},
    }
}

EXAMPLE_ERROR_413 = {
    "error": {
        "code": "PAYLOAD_TOO_LARGE",
        "message": "Request payload of 1050000 bytes exceeds the maximum allowed limit of 1000000 bytes.",
        "message_safe_for_user": "Request payload of 1050000 bytes exceeds the maximum allowed limit of 1000000 bytes.",
        "retryable": False,
        "correlation_id": "corr-413-example",
        "request_id": "req-413-example",
        "details_redacted": {"max_payload_size_bytes": 1000000, "received_payload_bytes": 1050000},
    }
}

EXAMPLE_ERROR_415 = {
    "error": {
        "code": "AUDIO_FORMAT_UNSUPPORTED",
        "message": "Audio format 'mp3' is unsupported.",
        "message_safe_for_user": "Audio format 'mp3' is unsupported.",
        "retryable": False,
        "correlation_id": "corr-415-example",
        "request_id": "req-415-example",
        "details_redacted": {"supported_formats": ["LINEAR16", "pcm_s16le", "pcm_u8", "pcm_s32le"]},
    }
}

EXAMPLE_ERROR_422 = {
    "error": {
        "code": "VALIDATION_ERROR",
        "message": "The request body or parameters failed validation.",
        "message_safe_for_user": "The request body or parameters failed validation.",
        "retryable": False,
        "correlation_id": "corr-422-example",
        "request_id": "req-422-example",
        "details_redacted": [
            {"field": "body.session_id", "message": "Field required", "type": "missing"}
        ],
    }
}

EXAMPLE_ERROR_500 = {
    "error": {
        "code": "INTERNAL_SERVER_ERROR",
        "message": "An unexpected internal server error occurred. Please try again later.",
        "message_safe_for_user": "An unexpected internal server error occurred. Please try again later.",
        "retryable": True,
        "correlation_id": "corr-500-example",
        "request_id": "req-500-example",
        "details_redacted": None,
    }
}

EXAMPLE_ERROR_503 = {
    "error": {
        "code": "SERVICE_UNAVAILABLE",
        "message": "The requested service or subsystem is currently unavailable. Please try again later.",
        "message_safe_for_user": "The requested service or subsystem is currently unavailable. Please try again later.",
        "retryable": True,
        "correlation_id": "corr-503-example",
        "request_id": "req-503-example",
        "details_redacted": {"component": "transcription_gateway"},
    }
}


def openapi_error_responses(*status_codes: int) -> Dict[int, Dict[str, Any]]:
    """Helper generating OpenAPI response specifications with typed error envelope examples."""
    mapping = {
        400: ("Bad Request / Malformed Syntax", EXAMPLE_ERROR_400),
        401: ("Unauthorized / Missing or Invalid Credentials", EXAMPLE_ERROR_401),
        403: ("Forbidden / Human-in-the-Loop Approval Required", EXAMPLE_ERROR_403),
        404: ("Resource Not Found", EXAMPLE_ERROR_404),
        409: ("Conflict / Invalid State Transition", EXAMPLE_ERROR_409),
        413: ("Payload Too Large", EXAMPLE_ERROR_413),
        415: ("Unsupported Media Type / Audio Format Unsupported", EXAMPLE_ERROR_415),
        422: ("Unprocessable Entity / Validation Failure", EXAMPLE_ERROR_422),
        500: ("Internal Server Error", EXAMPLE_ERROR_500),
        503: ("Service Unavailable", EXAMPLE_ERROR_503),
    }
    result = {}
    for code in status_codes:
        if code in mapping:
            desc, ex = mapping[code]
            result[code] = {
                "model": ErrorResponse,
                "description": desc,
                "content": {"application/json": {"example": ex}},
            }
    return result
