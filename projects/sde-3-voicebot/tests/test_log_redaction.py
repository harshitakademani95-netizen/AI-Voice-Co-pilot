"""
Workstream W3: Context & Reasoning Engine (Week 4 - Hardening)
Log Redaction Filter & Exception Logging Security Unit Tests

Author: Amruta A J (Team SDE 3)
Module: tests.test_log_redaction
Description:
    Validates RedactingLogFilter and middleware unhandled-exception logging:
    1. Redacts email, Bearer token, OpenAI sk- key, JWT, and password=... from
       record messages, format args, and exc_info / exc_text tracebacks.
    2. Covers handle_unhandled_exception() end-to-end ensuring no raw secrets
       leak into logger output or HTTP JSON response.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock

from fastapi import APIRouter

# Ensure project root and src/ are in sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
for p in (_SRC_DIR, _PROJECT_ROOT):
    p_str = str(p)
    if p_str not in sys.path:
        sys.path.insert(0, p_str)

from src.app import create_app
from src.core.middleware import handle_unhandled_exception, logger as middleware_logger
from src.core.security import RedactingLogFilter, install_redacting_log_filter


SENSITIVE_EMAIL = "leak.user@example.org"
SENSITIVE_BEARER = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secretpayload"
SENSITIVE_SK = "sk-liveSecretKey998877665544332211"
SENSITIVE_JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyMTIzIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
SENSITIVE_PASSWORD_ASSIGN = "password=UltraSecretPass99"


class TestLogRedaction(unittest.TestCase):
    """Test suite verifying log message, args, and traceback redaction."""

    def _assert_no_raw_secrets(self, text: str) -> None:
        self.assertNotIn(SENSITIVE_EMAIL, text)
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secretpayload", text)
        self.assertNotIn(SENSITIVE_SK, text)
        self.assertNotIn(SENSITIVE_JWT, text)
        self.assertNotIn("UltraSecretPass99", text)

        self.assertIn("[REDACTED_EMAIL]", text)
        self.assertIn("Bearer [REDACTED]", text)
        self.assertIn("sk-[REDACTED]", text)
        self.assertIn("[REDACTED_SECRET]", text)
        self.assertIn("password=[REDACTED]", text)

    def test_redacting_log_filter_message_args_and_traceback(self) -> None:
        """RedactingLogFilter must redact record.getMessage(), args, and exc_text/exc_info."""
        test_logger = logging.getLogger("test.redacting_filter")
        test_logger.setLevel(logging.ERROR)
        install_redacting_log_filter(test_logger)

        secret_blob = (
            f"user={SENSITIVE_EMAIL} auth={SENSITIVE_BEARER} "
            f"key={SENSITIVE_SK} jwt={SENSITIVE_JWT} {SENSITIVE_PASSWORD_ASSIGN}"
        )

        with self.assertLogs("test.redacting_filter", level="ERROR") as captured:
            try:
                raise RuntimeError(f"Failure with {secret_blob}")
            except RuntimeError:
                test_logger.error("Arg payload: %s", secret_blob, exc_info=True)

        full_output = "\n".join(captured.output)
        self._assert_no_raw_secrets(full_output)

        # Also inspect the emitted LogRecord attributes directly
        rec = captured.records[0]
        self._assert_no_raw_secrets(rec.getMessage())
        self._assert_no_raw_secrets(rec.exc_text or "")
        self.assertIsNone(rec.args)

    def test_redacting_log_filter_existing_exc_text(self) -> None:
        """RedactingLogFilter must also redact pre-populated record.exc_text."""
        filt = RedactingLogFilter()
        record = logging.LogRecord(
            name="test.direct",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Operation failed for %s",
            args=(SENSITIVE_EMAIL,),
            exc_info=None,
        )
        record.exc_text = (
            f"Traceback (most recent call last):\n"
            f"ValueError: {SENSITIVE_BEARER} {SENSITIVE_SK} {SENSITIVE_JWT} {SENSITIVE_PASSWORD_ASSIGN}"
        )
        self.assertTrue(filt.filter(record))
        self._assert_no_raw_secrets(f"{record.getMessage()}\n{record.exc_text}")

    def test_handle_unhandled_exception_end_to_end_redaction(self) -> None:
        """handle_unhandled_exception must log exception type + redacted message and redacted traceback."""
        fake_request = MagicMock()
        fake_request.state.request_id = "req-redact-001"
        fake_request.state.correlation_id = "corr-redact-001"

        secret_exc_msg = (
            f"Crash for {SENSITIVE_EMAIL} using {SENSITIVE_BEARER}, "
            f"{SENSITIVE_SK}, {SENSITIVE_JWT}, {SENSITIVE_PASSWORD_ASSIGN}"
        )

        with self.assertLogs(middleware_logger.name, level="ERROR") as captured:
            try:
                raise ValueError(secret_exc_msg)
            except ValueError as exc:
                response = handle_unhandled_exception(fake_request, exc)

        self.assertEqual(response.status_code, 500)
        body_text = response.body.decode("utf-8")
        self.assertIn("INTERNAL_SERVER_ERROR", body_text)
        self.assertNotIn("UltraSecretPass99", body_text)
        self.assertNotIn(SENSITIVE_SK, body_text)

        full_output = "\n".join(captured.output)
        self.assertIn("ValueError", full_output)
        self._assert_no_raw_secrets(full_output)

    def test_fastapi_app_unhandled_exception_middleware_end_to_end(self) -> None:
        """FastAPI unhandled exception through RequestCorrelationMiddleware must redact logs."""
        from starlette.testclient import TestClient

        app = create_app()
        boom_router = APIRouter()

        @boom_router.get("/__test_boom_redaction")
        def _boom():
            raise RuntimeError(
                f"Boom: {SENSITIVE_EMAIL} | {SENSITIVE_BEARER} | {SENSITIVE_SK} | "
                f"{SENSITIVE_JWT} | {SENSITIVE_PASSWORD_ASSIGN}"
            )

        app.include_router(boom_router)

        with self.assertLogs("backend.middleware", level="ERROR") as captured:
            with TestClient(app, raise_server_exceptions=False) as client:
                resp = client.get("/__test_boom_redaction")

        self.assertEqual(resp.status_code, 500)
        full_output = "\n".join(captured.output)
        self.assertIn("RuntimeError", full_output)
        self._assert_no_raw_secrets(full_output)

    def test_root_handler_redacts_child_logger_and_install_is_idempotent(self) -> None:
        """
        Attaching a capturing handler on root logger must redact records propagated
        from child loggers (e.g. src.reasoning.llm_client), and repeated create_app()
        calls must not add duplicate RedactingLogFilter instances.
        """
        root_logger = logging.getLogger()
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        root_logger.addHandler(handler)
        prev_level = root_logger.level
        root_logger.setLevel(logging.ERROR)

        try:
            create_app()
            create_app()

            # Verify idempotency on root logger, root handler, and backend.middleware
            self.assertEqual(sum(1 for f in root_logger.filters if isinstance(f, RedactingLogFilter)), 1)
            self.assertEqual(sum(1 for f in handler.filters if isinstance(f, RedactingLogFilter)), 1)
            mw_log = logging.getLogger("backend.middleware")
            self.assertEqual(sum(1 for f in mw_log.filters if isinstance(f, RedactingLogFilter)), 1)

            child_logger = logging.getLogger("src.reasoning.llm_client")
            try:
                raise RuntimeError(
                    f"Downstream error for {SENSITIVE_EMAIL} auth={SENSITIVE_BEARER} "
                    f"key={SENSITIVE_SK} jwt={SENSITIVE_JWT} {SENSITIVE_PASSWORD_ASSIGN}"
                )
            except RuntimeError:
                child_logger.error(
                    "LLM client error for %s with %s and %s",
                    SENSITIVE_EMAIL,
                    SENSITIVE_BEARER,
                    SENSITIVE_SK,
                    exc_info=True,
                )

            captured_output = stream.getvalue()
            self._assert_no_raw_secrets(captured_output)
        finally:
            root_logger.removeHandler(handler)
            root_logger.setLevel(prev_level)


if __name__ == "__main__":
    unittest.main()
