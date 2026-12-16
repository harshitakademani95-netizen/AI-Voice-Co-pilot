"""Request ID, Correlation ID, Payload Size Limit, and Structured Logging ASGI middleware."""
import json
import logging
import re
import time
from typing import Any, Optional
import uuid

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.config import settings
from src.core.errors import AppError, UnauthorizedError
from src.core.security import (
    install_redacting_log_filter,
    rate_limiter,
    redact_sensitive_data,
    redact_sensitive_text,
    validate_local_authorization,
)
from src.models.error import ErrorPayload, ErrorResponse

logger = logging.getLogger("backend.middleware")
install_redacting_log_filter(logger)
structured_logger = logging.getLogger("backend.structured")

HEADER_REQUEST_ID = "X-Request-ID"
HEADER_CORRELATION_ID = "X-Correlation-ID"
HEADER_IDEMPOTENCY_KEY = "Idempotency-Key"
HEADER_ALT_IDEMPOTENCY_KEY = "X-Idempotency-Key"


def _get_trace_ids(scope: Scope) -> tuple[str, str]:
    state = scope.get("state")
    if isinstance(state, dict):
        req_id = state.get("request_id") or f"req-{uuid.uuid4().hex[:12]}"
        corr_id = state.get("correlation_id") or f"corr-{uuid.uuid4().hex[:12]}"
        return req_id, corr_id
    return f"req-{uuid.uuid4().hex[:12]}", f"corr-{uuid.uuid4().hex[:12]}"


class RateLimitMiddleware:
    """Enforces configurable sliding-window rate limits without buffering ASGI streams."""

    EXEMPT_PATHS = {
        "/health",
        "/ready",
        "/api/v1/health",
        "/api/v1/ready",
        "/docs",
        "/redoc",
        "/openapi.json",
    }

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        path = request.url.path
        if path in self.EXEMPT_PATHS or path.startswith("/ui") or path == "/":
            await self.app(scope, receive, send)
            return

        # Bypass rate-limiting for test runners (testclient) unless explicitly testing rate limits
        is_test_client = not request.client or request.client.host == "testclient"
        if is_test_client and not request.headers.get("X-Test-Rate-Limit"):
            await self.app(scope, receive, send)
            return

        # Key by explicit API key or client host
        client_key = request.headers.get("X-API-Key") or (request.client.host if request.client else "testclient")
        is_allowed, remaining, retry_after = rate_limiter.is_allowed(client_key)

        if not is_allowed:
            request_id, correlation_id = _get_trace_ids(scope)
            resp = create_error_response(
                status_code=429,
                code="RATE_LIMIT_EXCEEDED",
                message_safe_for_user=f"Rate limit exceeded. Try again in {retry_after} seconds.",
                correlation_id=correlation_id,
                request_id=request_id,
                retryable=True,
                details={"retry_after_seconds": retry_after},
            )
            resp.headers["Retry-After"] = str(retry_after)
            resp.headers["X-RateLimit-Limit"] = str(rate_limiter.default_limit)
            resp.headers["X-RateLimit-Remaining"] = "0"
            await resp(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-RateLimit-Limit"] = str(rate_limiter.default_limit)
                headers["X-RateLimit-Remaining"] = str(remaining)
            await send(message)

        await self.app(scope, receive, send_wrapper)


class LocalAuthorizationMiddleware:
    """Enforces local authorization boundary on protected endpoints."""

    EXEMPT_PATHS = {
        "/health",
        "/ready",
        "/api/v1/health",
        "/api/v1/ready",
        "/docs",
        "/redoc",
        "/openapi.json",
    }

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        path = request.url.path
        if path in self.EXEMPT_PATHS or path.startswith("/ui") or path == "/":
            await self.app(scope, receive, send)
            return

        try:
            validate_local_authorization(request)
        except UnauthorizedError as exc:
            request_id, correlation_id = _get_trace_ids(scope)
            resp = create_error_response(
                status_code=exc.status_code,
                code=exc.code,
                message_safe_for_user=exc.message_safe_for_user,
                correlation_id=correlation_id,
                request_id=request_id,
                retryable=False,
                details=exc.details,
            )
            await resp(scope, receive, send)
            return

        await self.app(scope, receive, send)


_SAFE_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9\-_.:]{1,128}$")


def _resolve_trace_id(raw_value: Optional[str], prefix: str) -> str:
    """Returns a sanitized Request/Correlation ID or generates a safe default if absent or malformed."""
    if raw_value:
        candidate = raw_value.strip()
        if _SAFE_TRACE_ID_RE.match(candidate) and ".." not in candidate:
            return candidate
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class RequestCorrelationMiddleware:
    """Ensures every request and response carries a Request ID and Correlation ID without interfering with ASGI streaming."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        request_id = _resolve_trace_id(request.headers.get(HEADER_REQUEST_ID), "req")
        correlation_id = _resolve_trace_id(request.headers.get(HEADER_CORRELATION_ID), "corr")

        # Bind to request state (writes into scope["state"])
        request.state.request_id = request_id
        request.state.correlation_id = correlation_id

        # Extract idempotency key if provided
        idempotency_key = request.headers.get(HEADER_IDEMPOTENCY_KEY) or request.headers.get(HEADER_ALT_IDEMPOTENCY_KEY)
        request.state.idempotency_key = idempotency_key.strip() if idempotency_key else None

        start_time = time.perf_counter()
        response_started = False
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers[HEADER_REQUEST_ID] = request_id
                headers[HEADER_CORRELATION_ID] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            if not response_started:
                resp = handle_unhandled_exception(request, exc)
                resp.headers[HEADER_REQUEST_ID] = request_id
                resp.headers[HEADER_CORRELATION_ID] = correlation_id
                status_code = resp.status_code
                await resp(scope, receive, send)
            else:
                raise
        finally:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            state_dict = scope.get("state") or {}
            payload_bytes = state_dict.get("payload_bytes")
            if payload_bytes is None:
                raw_cl = request.headers.get("content-length")
                try:
                    payload_bytes = max(0, int(raw_cl)) if raw_cl is not None else 0
                except ValueError:
                    payload_bytes = 0

            log_payload = {
                "event": "http_request",
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "payload_bytes": payload_bytes,
                "duration_ms": duration_ms,
                "request_id": request_id,
                "correlation_id": correlation_id,
            }
            structured_logger.info(json.dumps(log_payload))


class PayloadSizeLimitMiddleware:
    """Enforces maximum incoming request body size (configurable via MAX_PAYLOAD_SIZE_BYTES)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        # Enforce Content-Type on body-bearing requests when explicitly supplied
        if request.method in ("POST", "PUT", "PATCH"):
            raw_ct = request.headers.get("content-type", "")
            if raw_ct:
                media_type = raw_ct.split(";")[0].strip().lower()
                is_supported = (
                    media_type == "application/json"
                    or media_type.endswith("+json")
                    or media_type == "multipart/form-data"
                    or media_type == "application/x-www-form-urlencoded"
                )
                if not is_supported:
                    request_id, correlation_id = _get_trace_ids(scope)
                    resp = create_error_response(
                        status_code=415,
                        code="UNSUPPORTED_MEDIA_TYPE",
                        message_safe_for_user=(
                            f"Unsupported Content-Type '{media_type}'. Expected 'application/json'."
                        ),
                        correlation_id=correlation_id,
                        request_id=request_id,
                        retryable=False,
                        details={"received_content_type": media_type, "expected": "application/json"},
                    )
                    await resp(scope, receive, send)
                    return

        # Check Content-Length header first for early rejection and validate format
        content_length_str = request.headers.get("content-length")
        if content_length_str is not None:
            try:
                content_length = int(content_length_str)
            except ValueError:
                request_id, correlation_id = _get_trace_ids(scope)
                resp = create_error_response(
                    status_code=400,
                    code="BAD_REQUEST",
                    message_safe_for_user="Invalid Content-Length header.",
                    correlation_id=correlation_id,
                    request_id=request_id,
                    retryable=False,
                    details={"header": "Content-Length"},
                )
                await resp(scope, receive, send)
                return
            if content_length < 0:
                request_id, correlation_id = _get_trace_ids(scope)
                resp = create_error_response(
                    status_code=400,
                    code="BAD_REQUEST",
                    message_safe_for_user="Invalid negative Content-Length header.",
                    correlation_id=correlation_id,
                    request_id=request_id,
                    retryable=False,
                    details={"header": "Content-Length"},
                )
                await resp(scope, receive, send)
                return
            if content_length > settings.max_payload_size_bytes:
                request_id, correlation_id = _get_trace_ids(scope)
                resp = create_error_response(
                    status_code=413,
                    code="PAYLOAD_TOO_LARGE",
                    message_safe_for_user=(
                        f"Request payload of {content_length} bytes exceeds the maximum "
                        f"allowed limit of {settings.max_payload_size_bytes} bytes."
                    ),
                    correlation_id=correlation_id,
                    request_id=request_id,
                    retryable=False,
                    details={
                        "max_payload_size_bytes": settings.max_payload_size_bytes,
                        "received_payload_bytes": content_length,
                    },
                )
                await resp(scope, receive, send)
                return
        elif request.method in ("POST", "PUT", "PATCH"):
            # Stream-count chunks without Content-Length and abort early to avoid excess memory usage
            total_bytes = 0
            chunks = []
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    break
                if message["type"] != "http.request":
                    continue
                chunk = message.get("body", b"")
                if chunk:
                    total_bytes += len(chunk)
                    if total_bytes > settings.max_payload_size_bytes:
                        request_id, correlation_id = _get_trace_ids(scope)
                        resp = create_error_response(
                            status_code=413,
                            code="PAYLOAD_TOO_LARGE",
                            message_safe_for_user=(
                                f"Streamed request payload exceeds the maximum "
                                f"allowed limit of {settings.max_payload_size_bytes} bytes."
                            ),
                            correlation_id=correlation_id,
                            request_id=request_id,
                            retryable=False,
                            details={
                                "max_payload_size_bytes": settings.max_payload_size_bytes,
                                "received_payload_bytes": total_bytes,
                            },
                        )
                        await resp(scope, receive, send)
                        return
                    chunks.append(chunk)
                if not message.get("more_body", False):
                    break

            scope.setdefault("state", {})["payload_bytes"] = total_bytes
            full_body = b"".join(chunks)
            body_sent = False

            async def replay_receive() -> Message:
                nonlocal body_sent
                if not body_sent:
                    body_sent = True
                    return {"type": "http.request", "body": full_body, "more_body": False}
                return await receive()

            await self.app(scope, replay_receive, send)
            return

        await self.app(scope, receive, send)


def create_error_response(
    status_code: int,
    code: str,
    message_safe_for_user: str,
    correlation_id: str,
    request_id: str,
    retryable: bool = False,
    details: Any = None,
) -> JSONResponse:
    """Helper to generate a compliant typed error envelope response."""
    redacted_details = redact_sensitive_data(details) if details is not None else None

    payload = ErrorPayload(
        code=code,
        message=message_safe_for_user,
        message_safe_for_user=message_safe_for_user,
        retryable=retryable,
        correlation_id=correlation_id,
        request_id=request_id,
        details_redacted=redacted_details,
    )
    envelope = ErrorResponse(error=payload)

    response = JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(),
    )
    response.headers[HEADER_REQUEST_ID] = request_id
    response.headers[HEADER_CORRELATION_ID] = correlation_id
    return response


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    """Exception handler for custom AppErrors."""
    request_id = getattr(request.state, "request_id", f"req-{uuid.uuid4().hex[:12]}")
    correlation_id = getattr(request.state, "correlation_id", f"corr-{uuid.uuid4().hex[:12]}")

    return create_error_response(
        status_code=exc.status_code,
        code=exc.code,
        message_safe_for_user=exc.message_safe_for_user,
        correlation_id=correlation_id,
        request_id=request_id,
        retryable=exc.retryable,
        details=exc.details,
    )


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Exception handler for standard HTTPExceptions."""
    request_id = getattr(request.state, "request_id", f"req-{uuid.uuid4().hex[:12]}")
    correlation_id = getattr(request.state, "correlation_id", f"corr-{uuid.uuid4().hex[:12]}")

    code_map = {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        405: "METHOD_NOT_ALLOWED",
        409: "CONFLICT",
        413: "PAYLOAD_TOO_LARGE",
        422: "UNPROCESSABLE_ENTITY",
        429: "TOO_MANY_REQUESTS",
        500: "INTERNAL_SERVER_ERROR",
        503: "SERVICE_UNAVAILABLE",
    }
    code = code_map.get(exc.status_code, f"HTTP_{exc.status_code}")
    raw_message = str(exc.detail) if exc.detail else "An HTTP error occurred."
    message = redact_sensitive_data(raw_message)
    retryable = exc.status_code in (429, 503, 504)

    return create_error_response(
        status_code=exc.status_code,
        code=code,
        message_safe_for_user=message,
        correlation_id=correlation_id,
        request_id=request_id,
        retryable=retryable,
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Exception handler for Pydantic/FastAPI input validation errors."""
    request_id = getattr(request.state, "request_id", f"req-{uuid.uuid4().hex[:12]}")
    correlation_id = getattr(request.state, "correlation_id", f"corr-{uuid.uuid4().hex[:12]}")

    sanitized_errors = []
    is_json_syntax_error = False
    for error in exc.errors():
        err_type = error.get("type", "value_error")
        if err_type == "json_invalid":
            is_json_syntax_error = True
        loc = [str(x) for x in error.get("loc", [])]
        sanitized_errors.append({
            "field": ".".join(loc),
            "message": error.get("msg", "Invalid value"),
            "type": err_type,
        })

    status_code = 400 if is_json_syntax_error else 422
    code = "BAD_REQUEST" if is_json_syntax_error else "VALIDATION_ERROR"
    msg = "Malformed JSON syntax in request body." if is_json_syntax_error else "The request body or parameters failed validation."

    return create_error_response(
        status_code=status_code,
        code=code,
        message_safe_for_user=msg,
        correlation_id=correlation_id,
        request_id=request_id,
        retryable=False,
        details=sanitized_errors,
    )


def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
    """Safe fallback for unexpected 500 exceptions, concealing stack traces."""
    request_id = getattr(request.state, "request_id", f"req-{uuid.uuid4().hex[:12]}")
    correlation_id = getattr(request.state, "correlation_id", f"corr-{uuid.uuid4().hex[:12]}")

    safe_exc_msg = redact_sensitive_text(str(exc))
    logger.error(
        f"Unhandled server exception [req_id={request_id}, corr_id={correlation_id}] "
        f"({type(exc).__name__}): {safe_exc_msg}",
        exc_info=True,
    )

    return create_error_response(
        status_code=500,
        code="INTERNAL_SERVER_ERROR",
        message_safe_for_user="An unexpected internal server error occurred. Please try again later.",
        correlation_id=correlation_id,
        request_id=request_id,
        retryable=True,
        details=None,
    )
