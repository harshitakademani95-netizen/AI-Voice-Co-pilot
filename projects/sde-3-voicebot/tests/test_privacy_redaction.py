"""
Workstream W3: Context & Reasoning Engine (Week 4 - Day 25)
Sensitive Data Redaction and Privacy Unit Tests

Author: Amruta A J (Team SDE 3)
Module: tests.test_privacy_redaction
Description:
    Validates deterministic sensitive-data sanitization and redaction:
    1. Email redaction across various formatting patterns.
    2. Phone number redaction.
    3. Secret, private key, JWT, and Bearer token redaction.
    4. Credential assignment redaction (password=..., api_key=...).
    5. Preservation of ordinary non-sensitive technical text, code syntax, and numbers.
    6. Bitwise deterministic behavior across repeated executions.
    7. Sanitization inside prompt construction to guarantee raw secrets never enter prompts.
    8. Backward compatibility with recursive dictionary and error envelope redaction.
"""

from pathlib import Path
import sys
import unittest

# Ensure project root and src/ are in sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
for p in (_SRC_DIR, _PROJECT_ROOT):
    p_str = str(p)
    if p_str not in sys.path:
        sys.path.insert(0, p_str)

from src.core.security import (
    redact_sensitive_data,
    redact_sensitive_text,
)
from src.context.schemas import ContextItem, ContextType, DEFAULT_FRAME_TIMESTAMP
from src.prompts.versioned_prompts import build_versioned_prompt


class TestPrivacyRedaction(unittest.TestCase):
    """Test suite for Day 25 sensitive data redaction and privacy preservation."""

    def test_email_redaction(self) -> None:
        """Emails must be replaced with [REDACTED_EMAIL] while preserving surrounding text."""
        raw = "Contact support at alice.smith@example.com or dev-ops+infra@company.co.uk for help."
        redacted = redact_sensitive_text(raw)
        self.assertNotIn("alice.smith@example.com", redacted)
        self.assertNotIn("dev-ops+infra@company.co.uk", redacted)
        self.assertIn("[REDACTED_EMAIL]", redacted)
        self.assertTrue(redacted.startswith("Contact support at [REDACTED_EMAIL] or [REDACTED_EMAIL] for help."))

    def test_phone_number_redaction(self) -> None:
        """Phone numbers in various standard formats must be replaced with [REDACTED_PHONE]."""
        raw_samples = [
            "Call +1-555-123-4567 for urgent response.",
            "Office direct: (555) 123-4567 immediately.",
            "Desk line: 555-123-4567 is available.",
            "Dot notation: 555.123.4567 is available.",
            "Space notation: 555 123 4567 is available.",
            "Parentheses no space: (555)123-4567 is available.",
            "International format: +44 20 7946 0958 is available.",
            "Unformatted with plus: +15551234567 is available.",
        ]
        for sample in raw_samples:
            redacted = redact_sensitive_text(sample)
            self.assertIn("[REDACTED_PHONE]", redacted, f"Failed to redact phone in: {sample}")

    def test_phone_number_false_positives_preserved(self) -> None:
        """Technical identifiers, timestamps, and numbers must NOT be falsely redacted as phone numbers."""
        safe_samples = [
            "epoch timestamp: 1700000000",
            "10-digit database record_id: 1234567890",
            "transaction_id: 9876543210 confirmed",
            "request_id: 1029384756 processed in 12ms",
            "build passed with 0 errors and 12 warnings",
            "x = 5 + 10 * 20 = 205",
        ]
        for sample in safe_samples:
            redacted = redact_sensitive_text(sample)
            self.assertEqual(redacted, sample, f"Technical number falsely redacted: {sample} -> {redacted}")

    def test_quoted_credential_values_with_spaces(self) -> None:
        """Credentials with spaces inside single/double quotes must be completely redacted."""
        test_cases = [
            ('password="my secret key"', "password=[REDACTED]"),
            ("password='my secret key'", "password=[REDACTED]"),
            ('api_key="value with spaces"', "api_key=[REDACTED]"),
            ("token=abc123", "token=[REDACTED]"),
            ('secret: "value with spaces"', "secret: [REDACTED]"),
            ('password=""', "password=[REDACTED]"),
            ("password=''", "password=[REDACTED]"),
            ('password="my secret key", next_field=1', "password=[REDACTED], next_field=1"),
            ('PASSWORD="UPPERCASE SECRET" and text', 'PASSWORD=[REDACTED] and text'),
            (
                "Config: password=\"secret space\", api_key='key space', token=plain",
                "Config: password=[REDACTED], api_key=[REDACTED], token=[REDACTED]",
            ),
        ]
        for raw, expected in test_cases:
            redacted = redact_sensitive_text(raw)
            self.assertEqual(redacted, expected)
            self.assertNotIn("secret key", redacted)
            self.assertNotIn("value with spaces", redacted)
            self.assertNotIn("UPPERCASE SECRET", redacted)

    def test_api_key_and_bearer_redaction(self) -> None:
        """API keys (sk-...) and Bearer tokens must be safely redacted."""
        raw_openai = "Connecting with key sk-abcdef1234567890abcdef1234567890 to backend."
        redacted_openai = redact_sensitive_text(raw_openai)
        self.assertNotIn("sk-abcdef1234567890abcdef1234567890", redacted_openai)
        self.assertIn("sk-[REDACTED]", redacted_openai)

        raw_bearer = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.e30.t-IDN bug"
        redacted_bearer = redact_sensitive_text(raw_bearer)
        self.assertNotIn("Bearer eyJ", redacted_bearer)
        self.assertIn("Bearer [REDACTED]", redacted_bearer)

    def test_jwt_and_private_key_redaction(self) -> None:
        """JWT tokens and PEM private key blocks must be redacted to [REDACTED_SECRET]."""
        raw_jwt = "Token received: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozG66A"
        redacted_jwt = redact_sensitive_text(raw_jwt)
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", redacted_jwt)
        self.assertIn("[REDACTED_SECRET]", redacted_jwt)

        raw_pem = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEA0Y1m9/fakekeydatafakekeydata\n"
            "-----END RSA PRIVATE KEY-----"
        )
        redacted_pem = redact_sensitive_text(raw_pem)
        self.assertNotIn("BEGIN RSA PRIVATE KEY", redacted_pem)
        self.assertIn("[REDACTED_SECRET]", redacted_pem)

    def test_credential_assignment_redaction(self) -> None:
        """Key-value assignments for password, secret, api_key must be sanitized."""
        raw = 'Config options: password="SuperSecret123!", api_key=xyz987654321, secret_token="abc"'
        redacted = redact_sensitive_text(raw)
        self.assertNotIn("SuperSecret123!", redacted)
        self.assertNotIn("xyz987654321", redacted)
        self.assertIn("password=[REDACTED]", redacted)
        self.assertIn("api_key=[REDACTED]", redacted)

    def test_multiple_sensitive_entities_in_single_text(self) -> None:
        """A text block with mixed emails, keys, and phone numbers must redact all of them."""
        raw = (
            "Report from user@domain.com (phone: +1-555-123-4567):\n"
            "Failed auth with sk-1234567890abcdef1234567890\n"
            "Password used was password=admin_pass_123"
        )
        redacted = redact_sensitive_text(raw)
        self.assertNotIn("user@domain.com", redacted)
        self.assertNotIn("555-123-4567", redacted)
        self.assertNotIn("admin_pass_123", redacted)
        self.assertIn("[REDACTED_EMAIL]", redacted)
        self.assertIn("[REDACTED_PHONE]", redacted)
        self.assertIn("sk-[REDACTED]", redacted)
        self.assertIn("password=[REDACTED]", redacted)

    def test_ordinary_technical_context_preserved(self) -> None:
        """Technical expressions, code snippets, numbers, and symbols must not be over-redacted."""
        tech_samples = [
            "for key, val in mapping.items():",
            "dict.keys() returns an iterable view",
            "x = 5 + 10 * 20",
            "version: str = '2.1.0'",
            "build passed with 0 errors and 12 warnings",
            "status_code == 200",
            "class MyService:\n    def get_user_id(self): return 42",
        ]
        for sample in tech_samples:
            redacted = redact_sensitive_text(sample)
            self.assertEqual(redacted, sample, f"Technical sample altered unexpectedly: {sample} -> {redacted}")

    def test_redaction_is_strictly_deterministic(self) -> None:
        """Executing redaction repeatedly on identical input must produce identical output."""
        sample = (
            "User developer@company.com with key sk-abcdef1234567890abcdef1234567890 "
            "called 555-123-4567 with password=SecretPassword!"
        )
        first_pass = redact_sensitive_text(sample)
        for _ in range(50):
            self.assertEqual(redact_sensitive_text(sample), first_pass)

    def test_prompt_rendering_sanitizes_untrusted_context(self) -> None:
        """Versioned prompt templates must sanitize untrusted context items and queries before rendering."""
        sensitive_item = ContextItem(
            item_id="item-sensitive-001",
            context_type=ContextType.SCREEN,
            source="screen",
            content="Debug trace: user=john.doe@corp.org, session_token='Bearer eyJhbGciOiJIUzI1NiJ9.abc.def'",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_ref": "ocr_app.py"},
        )
        rendered = build_versioned_prompt(
            version="v1.0.0",
            context_items=[sensitive_item],
            user_query="Look up password=myPassword123 for contact +1-555-123-4567",
        )
        self.assertNotIn("john.doe@corp.org", rendered)
        self.assertNotIn("myPassword123", rendered)
        self.assertNotIn("+1-555-123-4567", rendered)
        self.assertIn("[REDACTED_EMAIL]", rendered)
        self.assertIn("password=[REDACTED]", rendered)
        self.assertIn("[REDACTED_PHONE]", rendered)

    def test_backward_compatibility_redact_sensitive_data(self) -> None:
        """redact_sensitive_data must continue to sanitize dict keys and nested structures correctly."""
        payload = {
            "api_key": "raw_secret_value",
            "user_email": "admin@example.com",
            "config": {
                "password": "nested_secret",
                "normal_field": "ok_value",
            },
            "history": [
                "Authorized via Bearer eyJhbGciOiJIUzI1NiJ9.test.sig",
                {"token": "secret_token"},
            ],
        }
        sanitized = redact_sensitive_data(payload)
        self.assertEqual(sanitized["api_key"], "[REDACTED]")
        self.assertEqual(sanitized["user_email"], "[REDACTED_EMAIL]")
        self.assertEqual(sanitized["config"]["password"], "[REDACTED]")
        self.assertEqual(sanitized["config"]["normal_field"], "ok_value")
        self.assertIn("Bearer [REDACTED]", sanitized["history"][0])
        self.assertEqual(sanitized["history"][1]["token"], "[REDACTED]")


if __name__ == "__main__":
    unittest.main()
