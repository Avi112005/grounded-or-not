"""Hostile or broken input must give a clear error, never a traceback or a
wrong-but-confident verdict, and never escape the files it was pointed at."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from grounded import InputError, check
from grounded.cases import CaseError, load_case
from grounded.checker import MAX_ANSWER_CHARS, MAX_CLAIMS, MAX_REFERENCE_CHARS

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / "cases" / "returns_policy.md"
REF = POLICY.read_text(encoding="utf-8")


def cli(*args, stdin=None):
    return subprocess.run(
        [sys.executable, "-m", "grounded", *args],
        cwd=ROOT,
        input=stdin,
        capture_output=True,
        timeout=60,
    )


class TestLibraryInputs(unittest.TestCase):
    def test_rejects_non_text(self):
        with self.assertRaises(InputError):
            check(REF, None)
        with self.assertRaises(InputError):
            check(b"bytes", "answer")

    def test_rejects_oversized_input(self):
        with self.assertRaises(InputError):
            check(REF, "a" * (MAX_ANSWER_CHARS + 1))
        with self.assertRaises(InputError):
            check("a " * (MAX_REFERENCE_CHARS // 2 + 1), "answer")

    def test_rejects_nul_and_empty_reference(self):
        with self.assertRaises(InputError):
            check(REF, "Gift cards\x00 are refundable")
        with self.assertRaises(InputError):
            check("   \n  ", "Gift cards are refundable")

    def test_empty_answer_is_no_claims_not_grounded(self):
        self.assertEqual(check(REF, "").verdict.value, "no_claims")
        self.assertEqual(check(REF, "!!! ...").verdict.value, "no_claims")

    def test_ansi_escapes_do_not_become_facts(self):
        report = check(REF, "Gift cards \x1b[31mare\x1b[0m non-refundable.")
        self.assertEqual(report.verdict.value, "grounded")

    def test_deterministic(self):
        answer = "Sale items can be returned for a full refund. Gift cards are refundable."
        first = check(REF, answer).to_dict()
        for _ in range(3):
            self.assertEqual(check(REF, answer).to_dict(), first)

    def test_too_many_claims_is_refused(self):
        with self.assertRaisesRegex(InputError, "sentences"):
            check(REF, "Ok. " * (MAX_CLAIMS + 1))

    def test_worst_case_input_finishes(self):
        # Every passage shares the same words, so no passage can be skipped:
        # the slowest shape of input within the limits. Must finish, not hang.
        lines, i = [], 0
        while sum(map(len, lines)) < MAX_REFERENCE_CHARS - 200:
            lines.append(f"Items in category {i} ship within {i % 30 + 1} days of the order.\n")
            i += 1
        answer = " ".join(f"Items in group {j} ship within {j % 29 + 2} days." for j in range(MAX_CLAIMS))
        report = check("".join(lines), answer[:MAX_ANSWER_CHARS])
        self.assertEqual(len(report.claims), MAX_CLAIMS)

    def test_repeated_reference_is_deduplicated(self):
        report = check((REF + "\n") * 300, "Gift cards are refundable.")
        self.assertEqual(report.verdict.value, "contradicts_reference")


class TestCaseFiles(unittest.TestCase):
    def _case(self, directory, body):
        path = Path(directory) / "evil.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def test_reference_path_cannot_escape_cases_dir(self):
        with tempfile.TemporaryDirectory() as d:
            inner = Path(d) / "cases"
            inner.mkdir()
            (Path(d) / "secret.txt").write_text("top secret", encoding="utf-8")
            body = {"reference": "../secret.txt", "answer": "x", "expect": {"verdict": "grounded"}}
            with self.assertRaisesRegex(CaseError, "escapes"):
                load_case(self._case(inner, body))

    def test_absolute_reference_path_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            body = {"reference": str(POLICY), "answer": "x", "expect": {"verdict": "grounded"}}
            with self.assertRaisesRegex(CaseError, "escapes"):
                load_case(self._case(d, body))

    def test_malformed_case_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as d:
            for body in ([], {"answer": 3}, {"reference": "x", "answer": "y", "expect": {}}):
                with self.assertRaises(CaseError):
                    load_case(self._case(d, body))


class TestCommandLine(unittest.TestCase):
    def test_check_and_exit_codes(self):
        ok = cli("check", "-r", str(POLICY), "--answer-text", "Gift cards are non-refundable.", "--strict")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn(b"grounded", ok.stdout)

        bad = cli("check", "-r", str(POLICY), "--answer-text", "Gift cards are refundable.", "--strict")
        self.assertEqual(bad.returncode, 1)
        self.assertIn(b"CONTRADICTED", bad.stdout)

    def test_json_output_is_valid_and_ascii(self):
        out = cli("check", "-r", str(POLICY), "--answer-text", "Gift cards \u2019 are refundable.", "--json")
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(data["verdict"], "contradicts_reference")
        out.stdout.decode("ascii")  # raises if anything non-ASCII slipped through

    def test_answer_from_stdin(self):
        out = cli("check", "-r", str(POLICY), "-a", "-", stdin="Gift cards are refundable.".encode())
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(b"CONTRADICTED", out.stdout)

    def test_terminal_output_strips_control_characters(self):
        out = cli("check", "-r", str(POLICY), "--answer-text", "Free \x07alterations\x9b2J forever.")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn(b"\x07", out.stdout)
        self.assertNotIn(b"\x1b", out.stdout)
        self.assertNotIn("\x9b".encode("utf-8"), out.stdout)

    def test_bad_files_exit_2_without_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "blob.bin"
            binary.write_bytes(b"\xff\xfe\x00\x81garbage")
            for args in (
                ("check", "-r", str(Path(d) / "missing.md"), "--answer-text", "x"),
                ("check", "-r", str(binary), "--answer-text", "x"),
                ("check", "-r", "-", "-a", "-"),
                ("cases", str(Path(d) / "nope")),
            ):
                out = cli(*args, stdin=b"")
                self.assertEqual(out.returncode, 2, args)
                self.assertNotIn(b"Traceback", out.stderr, args)
                self.assertTrue(out.stderr.startswith(b"error:"), out.stderr)

    def test_bundled_cases_command(self):
        out = cli("cases")
        self.assertEqual(out.returncode, 0, out.stdout.decode(errors="replace"))
        self.assertIn(b"all cases pass", out.stdout)


if __name__ == "__main__":
    unittest.main()
