"""Structured logging configuration for backend services with strict hygiene enforcement."""
import logging
import sys
from typing import Optional, Union

from src.config import settings
from src.core.security import SENSITIVE_KEY_PATTERNS, redact_sensitive_data

BACKEND_LOGGER_NAME = "backend"

_STANDARD_LOG_ATTRS = frozenset({
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
    "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
    "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "message", "asctime", "taskName",
})


class SensitiveDataFilter(logging.Filter):
    """Logging filter that scrubs credentials, tokens, authorization headers,
    audio, transcript, and screen payloads from all emitted log records.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            if isinstance(record.args, dict):
                record.args = redact_sensitive_data(record.args)
            elif isinstance(record.args, (list, tuple)):
                record.args = tuple(redact_sensitive_data(arg) for arg in record.args)
        elif isinstance(record.msg, (str, dict, list)):
            record.msg = redact_sensitive_data(record.msg)

        for key in list(record.__dict__.keys()):
            if key in _STANDARD_LOG_ATTRS:
                continue
            val = record.__dict__[key]
            if SENSITIVE_KEY_PATTERNS.search(str(key)):
                record.__dict__[key] = "[REDACTED]"
            elif isinstance(val, (str, dict, list, tuple)):
                record.__dict__[key] = redact_sensitive_data(val)
        return True


class RedactingFormatter(logging.Formatter):
    """Logging formatter that ensures formatted strings have sensitive data redacted."""

    def format(self, record: logging.LogRecord) -> str:
        s = super().format(record)
        return redact_sensitive_data(s)


class DynamicStdoutHandler(logging.StreamHandler):
    """StreamHandler that dynamically routes to current sys.stdout for test capture compatibility."""

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, value):
        pass


def configure_logging(level: Optional[Union[str, int]] = None) -> logging.Logger:
    """Configures structured logging on the 'backend' logger hierarchy.

    Attaches exactly one StreamHandler with sensitive data filter and formatter
    to write sanitized log messages to sys.stdout, sets propagate=False,
    and is idempotent (repeated calls do not add duplicate handlers).
    """
    logger = logging.getLogger(BACKEND_LOGGER_NAME)

    # Resolve log level
    lvl = level if level is not None else settings.log_level
    if isinstance(lvl, str):
        numeric_level = getattr(logging, lvl.upper(), logging.INFO)
    else:
        numeric_level = lvl

    logger.setLevel(numeric_level)
    logger.propagate = False

    # Attach sensitive data filter to the logger
    has_filter = any(isinstance(f, SensitiveDataFilter) for f in logger.filters)
    if not has_filter:
        logger.addFilter(SensitiveDataFilter())

    # Check if a StreamHandler is already present
    existing_handler = None
    for h in logger.handlers:
        if isinstance(h, logging.StreamHandler):
            existing_handler = h
            break

    if existing_handler is not None:
        existing_handler.setLevel(numeric_level)
        existing_handler.setFormatter(RedactingFormatter("%(message)s"))
        if not any(isinstance(f, SensitiveDataFilter) for f in existing_handler.filters):
            existing_handler.addFilter(SensitiveDataFilter())
        logger.handlers = [existing_handler]
    else:
        handler = DynamicStdoutHandler()
        handler.setFormatter(RedactingFormatter("%(message)s"))
        handler.setLevel(numeric_level)
        handler.addFilter(SensitiveDataFilter())
        logger.handlers = [handler]

    # Attach SensitiveDataFilter across root, Uvicorn, and FastAPI hierarchies
    shared_filter = SensitiveDataFilter()
    for target_logger in (
        logging.getLogger(),
        logging.getLogger("uvicorn"),
        logging.getLogger("uvicorn.error"),
        logging.getLogger("uvicorn.access"),
        logging.getLogger("fastapi"),
    ):
        if not any(isinstance(f, SensitiveDataFilter) for f in target_logger.filters):
            target_logger.addFilter(shared_filter)

    return logger

