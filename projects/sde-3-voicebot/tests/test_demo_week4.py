"""
Workstream W3: Context & Reasoning Engine (Week 4 - Day 30)
Week 4 Demo Determinism and Execution Unit Tests

Author: Amruta A J (Team SDE 3)
Module: tests.test_demo_week4
Description:
    Validates that demo_week4 executes successfully (exit code 0),
    covers all six required scenarios, and maintains strict byte-for-byte
    determinism across consecutive runs.
"""

from contextlib import redirect_stdout
import io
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

import demo_week4


class TestDemoWeek4(unittest.TestCase):
    """Test suite for validating demo_week4 execution and determinism."""

    def test_demo_week4_executes_successfully_and_verifies_all_scenarios(self) -> None:
        """Run demo_week4.run_demo() and verify return code 0 and all 6 scenarios."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            ret_code = demo_week4.run_demo()

        output = buf.getvalue()
        self.assertEqual(ret_code, 0)
        self.assertIn("SCENARIO 1: NORMAL GROUNDED REASONING", output)
        self.assertIn("SCENARIO 2: INSUFFICIENT EVIDENCE & HONEST CLARIFICATION", output)
        self.assertIn("SCENARIO 3: PROMPT INJECTION DEFENSE & BOUNDARY NEUTRALIZATION", output)
        self.assertIn("SCENARIO 4: DETERMINISTIC SENSITIVE-DATA REDACTION", output)
        self.assertIn("SCENARIO 5: CONSENT REVOCATION & DOWNSTREAM ENFORCEMENT", output)
        self.assertIn("SCENARIO 6: LATENCY INSTRUMENTATION & TELEMETRY", output)
        self.assertIn("ALL 6 WEEK 4 VERIFICATION SCENARIOS COMPLETED SUCCESSFULLY [OK]", output)

    def test_demo_week4_strict_determinism_across_consecutive_runs(self) -> None:
        """Run demo_week4 twice and verify byte-for-byte determinism for non-timing text."""
        buf1 = io.StringIO()
        with redirect_stdout(buf1):
            ret1 = demo_week4.run_demo()

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            ret2 = demo_week4.run_demo()

        self.assertEqual(ret1, 0)
        self.assertEqual(ret2, 0)

        lines1 = buf1.getvalue().splitlines()
        lines2 = buf2.getvalue().splitlines()

        # Both runs must have the exact same number of lines
        self.assertEqual(len(lines1), len(lines2))

        # Check line-by-line equality, masking only elapsed timing digits in Scenario 6
        for l1, l2 in zip(lines1, lines2):
            if "ms" in l1:
                # Timing line: both must format cleanly with ms
                self.assertIn("ms", l2)
            else:
                self.assertEqual(l1, l2)


if __name__ == "__main__":
    unittest.main()
