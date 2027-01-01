"""
Workstream W3: Context & Reasoning Engine (Week 4 - Hardening)
Documentation & Golden Dataset Consistency Unit Tests

Author: Amruta A J (Team SDE 3)
Module: tests.test_docs_consistency
Description:
    Prevents documentation drift between code defaults/counts and Markdown specs:
    1. Verifies docs/DATA_HANDLING.md matches all CaptureConfig() default values.
    2. Verifies docs/DATA_HANDLING.md includes the explicit Retention table and
       no-disk/no-database statement.
    3. Verifies len(build_golden_dataset()) matches the scenario count stated in
       docs/PROMPT_REGISTRY.md, tests/golden_dataset.py, and tests/test_golden_dataset.py.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import unittest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
for p in (_SRC_DIR, _PROJECT_ROOT):
    p_str = str(p)
    if p_str not in sys.path:
        sys.path.insert(0, p_str)

from src.config import Settings
from src.context.capture_adapter import CaptureConfig
from src.reasoning.llm_client import LLMClientConfig
import tests.golden_dataset as golden_dataset_mod
import tests.test_golden_dataset as test_golden_dataset_mod


class TestDocsConsistency(unittest.TestCase):
    """Validates consistency between implementation defaults/counts and Week 4 docs."""

    def test_data_handling_matches_capture_config_defaults(self) -> None:
        """docs/DATA_HANDLING.md must accurately document every CaptureConfig() default."""
        doc_path = _PROJECT_ROOT / "docs" / "DATA_HANDLING.md"
        text = doc_path.read_text(encoding="utf-8")

        cfg = CaptureConfig()
        for field_name, val in cfg.model_dump().items():
            self.assertIn(f"`{field_name}`", text, f"Missing CaptureConfig field '{field_name}' in DATA_HANDLING.md")
            self.assertIn(f"`{val!r}`", text, f"Missing CaptureConfig default '{val!r}' for '{field_name}' in DATA_HANDLING.md")

    def test_data_handling_contains_retention_table_and_no_disk_statement(self) -> None:
        """docs/DATA_HANDLING.md must include the explicit Retention table and zero-disk statement."""
        doc_path = _PROJECT_ROOT / "docs" / "DATA_HANDLING.md"
        text = doc_path.read_text(encoding="utf-8")

        self.assertIn("Nothing is written to disk or a database", text)
        self.assertIn("until `withdraw_consent()` or process exit", text)
        for required_col in ("Data Item", "Where Held", "How Long", "Cleared By"):
            self.assertIn(required_col, text)
        for required_item in (
            "Pending frames",
            "Pending observations",
            "Buffered context",
            "Frame fingerprints",
            "Generator history",
            "Rendered prompts",
            "Reasoning results",
            "Latency reports",
            "Logs (redacted)",
        ):
            self.assertIn(required_item, text)

    def test_golden_dataset_count_matches_docstrings_and_prompt_registry(self) -> None:
        """len(build_golden_dataset()) must match the count stated in docs and docstrings."""
        actual_count = len(golden_dataset_mod.build_golden_dataset())

        # 1. tests/golden_dataset.py docstring
        gd_doc = golden_dataset_mod.build_golden_dataset.__doc__ or ""
        m_gd = re.search(r"(\d+)\s+deterministic golden test cases", gd_doc)
        self.assertIsNotNone(m_gd, "Could not find golden case count in build_golden_dataset docstring")
        self.assertEqual(int(m_gd.group(1)), actual_count)

        # 2. tests/test_golden_dataset.py module docstring
        tgd_doc = test_golden_dataset_mod.__doc__ or ""
        m_tgd = re.search(r"(\d+)\s+canonical golden test cases", tgd_doc)
        self.assertIsNotNone(m_tgd, "Could not find golden case count in tests/test_golden_dataset.py docstring")
        self.assertEqual(int(m_tgd.group(1)), actual_count)

        # 3. docs/PROMPT_REGISTRY.md
        pr_text = (_PROJECT_ROOT / "docs" / "PROMPT_REGISTRY.md").read_text(encoding="utf-8")
        m_pr = re.search(r"Verifies\s+(\d+)\s+golden benchmark scenarios", pr_text)
        self.assertIsNotNone(m_pr, "Could not find golden scenario count in docs/PROMPT_REGISTRY.md")
        self.assertEqual(int(m_pr.group(1)), actual_count)

    def test_mock_mode_defaults_to_true_when_env_unset(self) -> None:
        """Default mode must be mock when MOCK_MODE is unset in the environment."""
        had_var = "MOCK_MODE" in os.environ
        prev_val = os.environ.pop("MOCK_MODE", None)
        try:
            fresh_settings = Settings()
            self.assertTrue(fresh_settings.mock_mode)
            self.assertEqual(LLMClientConfig().provider, "mock")
        finally:
            if had_var and prev_val is not None:
                os.environ["MOCK_MODE"] = prev_val


if __name__ == "__main__":
    unittest.main()
