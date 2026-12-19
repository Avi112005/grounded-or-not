"""Score the checker against hand-labelled claims (eval/labelled_claims.json).

The tests ask "does it still do what it did?". This asks "how often is it
right?", and keeps the two numbers that matter apart:

* harmful passes: claims a human says are wrong (partial, contradicted or
  unsupported) that the checker calls supported. That is the failure the
  checker exists to prevent, so it's the headline number.
* false alarms: true claims the checker flags. Annoying, but a person
  reviewing a flag catches it.

Two splits: 'tune' is what the thresholds were developed on, so it flatters
the checker. 'heldout' is a different policy, written after the thresholds
were frozen. Report held-out.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .checker import Verdict, check

LABELS = ("supported", "partially_supported", "contradicted", "unsupported")
SPLITS = ("tune", "heldout")
MAX_EVAL_FILE_BYTES = 1_000_000


class EvalError(ValueError):
    pass


@dataclass(frozen=True)
class Item:
    id: str
    split: str
    policy: str
    label: str
    claim: str


@dataclass
class SplitScore:
    split: str
    rows: list[tuple[Item, str]] = field(default_factory=list)  # (item, predicted)

    @property
    def n(self) -> int:
        return len(self.rows)

    def _ids(self, pred) -> list[str]:
        return [it.id for it, p in self.rows if pred(it.label, p)]

    @property
    def exact(self) -> int:
        return len(self._ids(lambda t, p: t == p))

    @property
    def wrong_claims(self) -> int:
        return len(self._ids(lambda t, p: t != "supported"))

    @property
    def harmful_passes(self) -> list[str]:
        return self._ids(lambda t, p: t != "supported" and p == "supported")

    @property
    def true_claims(self) -> int:
        return len(self._ids(lambda t, p: t == "supported"))

    @property
    def false_alarms(self) -> list[str]:
        return self._ids(lambda t, p: t == "supported" and p != "supported")

    @property
    def contradictions(self) -> int:
        return len(self._ids(lambda t, p: t == "contradicted"))

    @property
    def contradictions_caught(self) -> int:
        return len(self._ids(lambda t, p: t == "contradicted" and p == "contradicted"))

    def confusion(self) -> Counter:
        return Counter((it.label, p) for it, p in self.rows)

    def to_dict(self) -> dict:
        return {
            "split": self.split,
            "claims": self.n,
            "exact_verdict": self.exact,
            "harmful_passes": self.harmful_passes,
            "wrong_claims": self.wrong_claims,
            "false_alarms": self.false_alarms,
            "true_claims": self.true_claims,
            "contradictions_caught": self.contradictions_caught,
            "contradictions": self.contradictions,
            "rows": [{"id": it.id, "label": it.label, "predicted": p} for it, p in self.rows],
        }


def _read_policy(root: Path, base: Path, relative: str) -> str:
    target = (base / relative).resolve()
    if root.resolve() not in target.parents:
        raise EvalError(f"policy path escapes the project: {relative}")
    if not target.is_file():
        raise EvalError(f"policy file not found: {relative}")
    try:
        return target.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise EvalError(f"policy file is not valid UTF-8: {relative}") from None


def load(path: Path) -> tuple[list[Item], dict[str, str]]:
    """Load labelled items and the policy texts they refer to."""
    if not path.is_file():
        raise EvalError(f"no such eval file: {path}")
    if path.stat().st_size > MAX_EVAL_FILE_BYTES:
        raise EvalError("eval file too large")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise EvalError(f"eval file is not valid JSON: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("policies"), dict):
        raise EvalError("eval file needs a 'policies' object")
    if not isinstance(data.get("items"), list):
        raise EvalError("eval file needs an 'items' list")

    root = path.resolve().parent.parent  # the project folder above eval/
    policies = {
        str(name): _read_policy(root, path.resolve().parent, str(rel))
        for name, rel in data["policies"].items()
    }
    items, seen = [], set()
    for raw in data["items"]:
        if not isinstance(raw, dict):
            raise EvalError("every item must be an object")
        try:
            item = Item(*(str(raw[k]) for k in ("id", "split", "policy", "label", "claim")))
        except KeyError as exc:
            raise EvalError(f"item missing field {exc}") from None
        if item.id in seen:
            raise EvalError(f"duplicate item id {item.id}")
        if item.split not in SPLITS:
            raise EvalError(f"{item.id}: split must be one of {SPLITS}")
        if item.label not in LABELS:
            raise EvalError(f"{item.id}: label must be one of {LABELS}")
        if item.policy not in policies:
            raise EvalError(f"{item.id}: unknown policy {item.policy}")
        seen.add(item.id)
        items.append(item)
    return items, policies


def run(items: list[Item], policies: dict[str, str]) -> dict[str, SplitScore]:
    scores = {s: SplitScore(s) for s in SPLITS}
    for item in items:
        report = check(policies[item.policy], item.claim)
        claims = [c for c in report.claims if c.verdict is not Verdict.NOT_A_CLAIM]
        if len(claims) != 1:
            raise EvalError(f"{item.id}: must be exactly one claim, checker saw {len(claims)}")
        scores[item.split].rows.append((item, claims[0].verdict.value))
    return scores


_SHORT = {"supported": "supp", "partially_supported": "part", "contradicted": "contr", "unsupported": "unsup"}


def _pct(a: int, b: int) -> str:
    return f"{a}/{b}" + (f"  ({a / b:.0%})" if b else "")


def render(score: SplitScore, title: str) -> str:
    lines = [title, ""]
    lines.append(f"  harmful passes (wrong claim called supported)  {_pct(len(score.harmful_passes), score.wrong_claims)}")
    lines.append(f"  false alarms (true claim flagged)               {_pct(len(score.false_alarms), score.true_claims)}")
    lines.append(f"  contradictions caught as contradicted           {_pct(score.contradictions_caught, score.contradictions)}")
    lines.append(f"  exact verdict                                   {_pct(score.exact, score.n)}")
    lines.append("")
    lines.append("  rows: human label, columns: checker")
    lines.append("  " + " " * 21 + "".join(f"{_SHORT[c]:>7}" for c in LABELS))
    conf = score.confusion()
    for t in LABELS:
        lines.append(f"  {t:<21}" + "".join(f"{conf[(t, p)] or '.':>7}" for p in LABELS))
    misses = [(it, p) for it, p in score.rows if it.label != p]
    if misses:
        lines += ["", "  disagreements:"]
        for it, p in misses:
            flag = "  <- harmful" if it.id in score.harmful_passes else ""
            lines.append(f"    {it.id}  {_SHORT[it.label]:>5} -> {_SHORT[p]:<5}  {it.claim}{flag}")
    return "\n".join(lines)


TITLES = {
    "heldout": "HELD-OUT  different policy, written after thresholds were frozen",
    "tune": "TUNING  the material thresholds were developed on (optimistic)",
}
