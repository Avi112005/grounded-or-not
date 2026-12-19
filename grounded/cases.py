"""Load and run the example cases in cases/*.json.

A case file names its reference document by a path relative to the case
file. That path is resolved and must stay inside the cases directory, so a
case file cannot be used to read arbitrary files off the machine.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .checker import MAX_ANSWER_CHARS, MAX_REFERENCE_CHARS, Report, check

MAX_CASE_FILE_BYTES = 256_000


class CaseError(ValueError):
    pass


@dataclass(frozen=True)
class Case:
    name: str
    path: Path
    reference: str
    answer: str
    required: tuple[str, ...]
    expect_verdict: str
    expect_claims: tuple[str, ...] | None
    expect_missing: tuple[str, ...] | None


def _read_inside(root: Path, relative: str, limit: int) -> str:
    target = (root / relative).resolve()
    if root.resolve() not in target.parents:
        raise CaseError(f"reference path escapes the cases directory: {relative}")
    if not target.is_file():
        raise CaseError(f"reference file not found: {relative}")
    if target.stat().st_size > limit * 4:
        raise CaseError(f"reference file too large: {relative}")
    try:
        return target.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise CaseError(f"reference file is not valid UTF-8: {relative}") from None


def load_case(path: Path) -> Case:
    if not path.is_file():
        raise CaseError(f"{path.name}: not a regular file")
    if path.stat().st_size > MAX_CASE_FILE_BYTES:
        raise CaseError(f"{path.name}: case file too large")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CaseError(f"{path.name}: not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise CaseError(f"{path.name}: top level must be an object")

    def field(key: str, kind: type, default=None):
        value = data.get(key, default)
        if not isinstance(value, kind):
            raise CaseError(f"{path.name}: '{key}' must be {kind.__name__}")
        return value

    expect = field("expect", dict)
    claims = expect.get("claims")
    missing = expect.get("missing_required")
    for key, value in (("claims", claims), ("missing_required", missing)):
        if value is not None and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            raise CaseError(f"{path.name}: expect.{key} must be a list of strings")
    required = field("required", list, [])
    if not all(isinstance(r, str) for r in required):
        raise CaseError(f"{path.name}: 'required' must be a list of strings")
    answer = field("answer", str)
    if len(answer) > MAX_ANSWER_CHARS:
        raise CaseError(f"{path.name}: answer too long")
    verdict = expect.get("verdict")
    if not isinstance(verdict, str):
        raise CaseError(f"{path.name}: expect.verdict must be a string")

    return Case(
        name=field("name", str, path.stem),
        path=path,
        reference=_read_inside(path.parent, field("reference", str), MAX_REFERENCE_CHARS),
        answer=answer,
        required=tuple(required),
        expect_verdict=verdict,
        expect_claims=tuple(claims) if claims is not None else None,
        expect_missing=tuple(missing) if missing is not None else None,
    )


def load_cases(directory: Path) -> list[Case]:
    if not directory.is_dir():
        raise CaseError(f"not a directory: {directory}")
    files = sorted(directory.glob("*.json"))
    if not files:
        raise CaseError(f"no *.json cases in {directory}")
    return [load_case(f) for f in files]


def run_case(case: Case) -> tuple[Report, list[str]]:
    """Run a case; return the report and a list of mismatches (empty = pass)."""
    report = check(case.reference, case.answer, list(case.required))
    problems = []
    if report.verdict.value != case.expect_verdict:
        problems.append(f"verdict: expected {case.expect_verdict}, got {report.verdict.value}")
    if case.expect_claims is not None:
        got = tuple(c.verdict.value for c in report.claims)
        if got != case.expect_claims:
            problems.append(f"claims: expected {list(case.expect_claims)}, got {list(got)}")
    if case.expect_missing is not None and tuple(report.missing_required) != case.expect_missing:
        problems.append(
            f"missing_required: expected {list(case.expect_missing)}, got {report.missing_required}"
        )
    return report, problems
