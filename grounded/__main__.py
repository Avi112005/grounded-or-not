"""Command line entry point.

    python -m grounded check --reference policy.md --answer answer.txt
    python -m grounded check --reference policy.md --answer-text "..." --json
    python -m grounded cases            # run the bundled example cases
    python -m grounded eval             # score against hand-labelled claims

Exit codes: 0 ok, 1 --strict and the answer is not fully grounded (or a
bundled case did not get its expected verdict), 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import evaluate
from .cases import CaseError, load_cases, run_case
from .checker import MAX_ANSWER_CHARS, MAX_REFERENCE_CHARS, InputError, Overall, Report, check
from .text import sanitize_for_terminal as clean

EXIT_OK, EXIT_UNGROUNDED, EXIT_BAD_INPUT = 0, 1, 2
DEFAULT_CASES = Path(__file__).resolve().parent.parent / "cases"
DEFAULT_EVAL = Path(__file__).resolve().parent.parent / "eval" / "labelled_claims.json"

_LABEL = {
    "supported": "SUPPORTED",
    "partially_supported": "PARTIAL",
    "contradicted": "CONTRADICTED",
    "unsupported": "UNSUPPORTED",
    "not_a_claim": "skipped",
}


def read_text(source: str, limit: int, what: str) -> str:
    """Read a UTF-8 file (or '-' for stdin) without ever loading more than limit."""
    max_bytes = limit * 4 + 4  # worst case UTF-8 width, plus a BOM
    try:
        if source == "-":
            raw = sys.stdin.buffer.read(max_bytes + 1)
        else:
            path = Path(source)
            if not path.is_file():
                raise InputError(f"{what}: no such file: {source}")
            with path.open("rb") as fh:
                raw = fh.read(max_bytes + 1)
    except OSError as exc:
        raise InputError(f"{what}: cannot read {source}: {exc.strerror}") from None
    if len(raw) > max_bytes:
        raise InputError(f"{what} is too large (limit {limit:,} characters)")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{what} is not valid UTF-8 (byte {exc.start})") from None


def render(report: Report) -> str:
    counts = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in report.counts.items() if n)
    lines = [f"VERDICT  {report.verdict.value}   ({counts or 'nothing to check'})", ""]
    for c in report.claims:
        lines.append(f"  [{_LABEL[c.verdict.value]:<12}] {clean(c.claim)}")
        if c.evidence and c.verdict.value != "not_a_claim":
            lines.append(f"  {'':14} evidence ({c.coverage:.0%} overlap): \"{clean(c.evidence)}\"")
        if c.verdict.value != "supported":
            lines.extend(f"  {'':14} - {clean(r)}" for r in c.reasons)
    if report.missing_required:
        lines += ["", "  Required facts the answer leaves out:"]
        lines.extend(f"    - {clean(m)}" for m in report.missing_required)
    return "\n".join(lines)


def cmd_check(args: argparse.Namespace) -> int:
    if args.reference == "-" and args.answer == "-":
        raise InputError("only one of --reference/--answer can read stdin")
    reference = read_text(args.reference, MAX_REFERENCE_CHARS, "reference")
    answer = args.answer_text if args.answer_text is not None else read_text(
        args.answer, MAX_ANSWER_CHARS, "answer"
    )
    required = list(args.require or [])
    if args.require_file:
        text = read_text(args.require_file, MAX_ANSWER_CHARS, "required facts")
        required += [line.strip() for line in text.splitlines() if line.strip()]

    report = check(reference, answer, required)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=True))
    else:
        print(render(report))
    if args.strict and report.verdict is not Overall.GROUNDED:
        return EXIT_UNGROUNDED
    return EXIT_OK


def cmd_cases(args: argparse.Namespace) -> int:
    failures = 0
    for case in load_cases(Path(args.dir)):
        report, problems = run_case(case)
        status = "ok  " if not problems else "FAIL"
        failures += bool(problems)
        print(f"{status} {case.name}  (expected {case.expect_verdict})")
        if args.verbose or problems:
            print(render(report))
            for p in problems:
                print(f"  !! {clean(p)}")
            print()
    print(f"\n{'all cases pass' if not failures else f'{failures} case(s) failed'}")
    return EXIT_UNGROUNDED if failures else EXIT_OK


def cmd_eval(args: argparse.Namespace) -> int:
    items, policies = evaluate.load(Path(args.file))
    scores = evaluate.run(items, policies)
    splits = evaluate.SPLITS if args.split == "all" else (args.split,)
    if args.json:
        print(json.dumps({s: scores[s].to_dict() for s in splits}, indent=2, ensure_ascii=True))
        return EXIT_OK
    # Held-out first: it's the honest number.
    for s in sorted(splits, key=lambda s: s != "heldout"):
        print(clean(evaluate.render(scores[s], evaluate.TITLES[s])))
        print()
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m grounded", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check", help="check one answer against a reference")
    p.add_argument("--reference", "-r", required=True, help="reference file, or - for stdin")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--answer", "-a", help="answer file, or - for stdin")
    src.add_argument("--answer-text", help="answer given inline")
    p.add_argument("--require", action="append", metavar="FACT", help="a fact the answer must state (repeatable)")
    p.add_argument("--require-file", help="file with one required fact per line")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--strict", action="store_true", help="exit 1 unless the answer is fully grounded")
    p.set_defaults(func=cmd_check)

    c = sub.add_parser("cases", help="run the bundled example cases")
    c.add_argument("dir", nargs="?", default=str(DEFAULT_CASES))
    c.add_argument("--verbose", "-v", action="store_true", help="print every report, not just failures")
    c.set_defaults(func=cmd_cases)

    e = sub.add_parser("eval", help="score against hand-labelled claims")
    e.add_argument("file", nargs="?", default=str(DEFAULT_EVAL))
    e.add_argument("--split", choices=["all", *evaluate.SPLITS], default="all")
    e.add_argument("--json", action="store_true", help="machine-readable output")
    e.set_defaults(func=cmd_eval)
    return parser


def main(argv: list[str] | None = None) -> int:
    # A Windows console on cp1252 would crash on the first curly quote in an
    # answer; degrade to "?" instead of a traceback.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (InputError, CaseError, evaluate.EvalError) as exc:
        print(f"error: {clean(str(exc))}", file=sys.stderr)
        return EXIT_BAD_INPUT


if __name__ == "__main__":
    sys.exit(main())
