"""Runs every cases/*.json file as its own test, so a failure names the case."""

import unittest
from pathlib import Path

from grounded.cases import load_cases, run_case

CASES_DIR = Path(__file__).resolve().parent.parent / "cases"


class TestExampleCases(unittest.TestCase):
    def test_core_cases_exist(self):
        # The brief asks for one supported, one not, one in between.
        verdicts = {c.expect_verdict for c in load_cases(CASES_DIR)}
        self.assertTrue({"grounded", "ungrounded", "partially_grounded"} <= verdicts)


def _make_test(case):
    def test(self):
        report, problems = run_case(case)
        detail = "\n".join(
            f"  {c.verdict.value:<20} {c.claim}  {c.reasons}" for c in report.claims
        )
        self.assertEqual(problems, [], f"\n{case.name}\n{detail}")

    return test


for _case in load_cases(CASES_DIR):
    setattr(TestExampleCases, f"test_{_case.path.stem}", _make_test(_case))


if __name__ == "__main__":
    unittest.main()
