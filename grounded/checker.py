"""Claim-by-claim grounding check of an answer against a reference text.

The pipeline for each claim (one sentence of the answer):

1. Find the reference passage (one sentence, or two adjacent ones) that
   covers the most of the claim's content words. That is the evidence.
2. If too little of the claim is covered, the reference is not talking about
   this: UNSUPPORTED.
3. If the evidence is on topic but states a different number for the same
   unit, or the opposite polarity: CONTRADICTED.
4. If the claim adds a number, an absolute ("always", "guaranteed"), drops
   a qualifier the reference has ("may", "up to"), or carries more than one
   word the reference never uses: PARTIAL, with the reasons listed.
5. Otherwise: SUPPORTED.

Nothing here calls a model or the network. Same input, same output.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from enum import Enum

from . import facts
from .text import FILLER, content_stems, fold, split_sentences, stem, tokenize

# Input limits. Work grows with claims x matching passages, so cap what an
# untrusted caller can ask for. 500k characters is a ~75k-word policy; a
# support answer longer than 20k characters is not a support answer.
MAX_REFERENCE_CHARS = 500_000
MAX_ANSWER_CHARS = 20_000
MAX_CLAIMS = 400
MAX_REQUIRED_FACTS = 200

# Thresholds, tuned on the bundled cases and on nothing else. See README for
# what they get wrong.
ON_TOPIC = 0.6        # share of claim words the evidence must contain
SUPPORTED_AT = 0.75   # ...to count as supported, given no other problem
MAX_NOVEL_WORDS = 1   # claim words absent from the *whole* reference we tolerate
OFF_TOPIC_BELOW = 0.25
REQUIRED_COVERED_AT = 0.6


class InputError(ValueError):
    """Raised for input the checker refuses to process."""


class Verdict(str, Enum):
    SUPPORTED = "supported"
    PARTIAL = "partially_supported"
    CONTRADICTED = "contradicted"
    UNSUPPORTED = "unsupported"
    NOT_A_CLAIM = "not_a_claim"


class Overall(str, Enum):
    GROUNDED = "grounded"
    INCOMPLETE = "grounded_but_incomplete"
    PARTIAL = "partially_grounded"
    CONTRADICTED = "contradicts_reference"
    UNGROUNDED = "ungrounded"
    OFF_TOPIC = "off_topic"
    NO_CLAIMS = "no_claims"


@dataclass(frozen=True)
class _Unit:
    """A sentence, pre-analysed once so matching is cheap."""

    text: str
    tokens: tuple[str, ...]
    stems: frozenset[str]


@dataclass(frozen=True)
class ClaimResult:
    claim: str
    verdict: Verdict
    coverage: float
    evidence: str | None = None
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "reasons", tuple(self.reasons))


@dataclass
class Report:
    verdict: Overall
    claims: list[ClaimResult]
    missing_required: list[str] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        out = {v.value: 0 for v in Verdict}
        for c in self.claims:
            out[c.verdict.value] += 1
        return out

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict.value,
            "counts": self.counts,
            "missing_required": list(self.missing_required),
            "claims": [
                {
                    **asdict(c),
                    "verdict": c.verdict.value,
                    "coverage": round(c.coverage, 3),
                    "reasons": list(c.reasons),
                }
                for c in self.claims
            ],
        }


def _analyse(sentence: str) -> _Unit:
    tokens = tuple(tokenize(sentence))
    return _Unit(sentence, tokens, frozenset(content_stems(list(tokens))))


def _windows(units: list[_Unit]) -> list[_Unit]:
    """Single sentences plus each adjacent pair.

    Answers often fuse two neighbouring policy sentences into one; pairs let
    that still match without opening the door to stitching the whole
    document together.
    """
    out = list(units)
    for a, b in zip(units, units[1:]):
        out.append(_Unit(f"{a.text} {b.text}", a.tokens + b.tokens, a.stems | b.stems))
    return out


class _Index:
    """Passages plus a stem -> passage inverted index.

    Scoring only touches passages that share a word with the claim, instead
    of every passage in the document for every claim.
    """

    def __init__(self, units: list[_Unit]):
        self.windows = _windows(units)
        self.n_singles = len(units)
        self.postings: dict[str, list[int]] = defaultdict(list)
        for idx, w in enumerate(self.windows):
            for s in w.stems:
                self.postings[s].append(idx)
        self.stems = frozenset(self.postings)

    def hits(self, stems: frozenset[str], singles_only: bool = False) -> Counter:
        counts: Counter = Counter()
        for s in stems:
            for idx in self.postings.get(s, ()):
                if singles_only and idx >= self.n_singles:
                    break  # postings are in index order; pairs come last
                counts[idx] += 1
        return counts

    def best(self, claim: _Unit) -> tuple[_Unit | None, float]:
        best, best_key = None, (0.0, 0, 0.0, 0)
        n = len(claim.stems)
        for idx, hit in self.hits(claim.stems).items():
            w = self.windows[idx]
            # Prefer more coverage, then a single sentence over a pair, then
            # the tighter passage, then the earliest one (for determinism).
            key = (hit / n, 0 if idx < self.n_singles else -1, hit / len(w.stems), -idx)
            if key > best_key:
                best, best_key = w, key
        return best, best_key[0]


_FILLER_STEMS = frozenset(stem(f) for f in FILLER)


def _is_filler(unit: _Unit) -> bool:
    return unit.stems <= _FILLER_STEMS and not facts.quantities(list(unit.tokens))


def _surface_words(claim: _Unit, missing: set[str]) -> list[str]:
    """Map missing stems back to the words the claim actually used."""
    seen, out = set(), []
    for tok in claim.tokens:
        s = stem(tok)
        if s in missing and s not in seen:
            seen.add(s)
            out.append(tok)
    return out


def _judge(claim: _Unit, index: _Index) -> ClaimResult:
    if not claim.stems and not facts.quantities(list(claim.tokens)):
        return ClaimResult(claim.text, Verdict.NOT_A_CLAIM, 0.0, reasons=["no checkable content"])
    if _is_filler(claim):
        return ClaimResult(claim.text, Verdict.NOT_A_CLAIM, 0.0, reasons=["conversational filler"])

    evidence, coverage = index.best(claim) if claim.stems else (None, 0.0)
    novel = claim.stems - index.stems

    if evidence is None or coverage < ON_TOPIC:
        words = _surface_words(claim, novel or set(claim.stems))
        return ClaimResult(
            claim.text,
            Verdict.UNSUPPORTED,
            coverage,
            evidence.text if evidence else None,
            [f"reference does not cover: {', '.join(words)}"] if words else
            ["reference has no passage about this"],
        )

    c_tokens, e_tokens = list(claim.tokens), list(evidence.tokens)
    c_qty, e_qty = facts.quantities(c_tokens), facts.quantities(e_tokens)

    # --- contradictions ---------------------------------------------------
    # The best-overlapping passage is not always the one the claim is really
    # about. "Sale items can be returned for a full refund" overlaps most with
    # the general returns sentence, but the word that makes it specific,
    # "sale", lives in "Sale items ... cannot be returned". So also check any
    # on-topic sentence that holds claim words the best passage lacks.
    uncovered = claim.stems - evidence.stems
    candidates = [(evidence, coverage)]
    if uncovered:
        holders = index.hits(uncovered, singles_only=True)
        overlap = index.hits(claim.stems, singles_only=True)
        for idx in sorted(holders):
            s = index.windows[idx]
            s_cov = overlap[idx] / len(claim.stems)
            if s is not evidence and s_cov >= ON_TOPIC:
                candidates.append((s, s_cov))

    for passage, p_cov in candidates:
        p_tokens = list(passage.tokens)
        p_qty = e_qty if passage is evidence else facts.quantities(p_tokens)
        conflicts = []
        for q in c_qty:
            if any(q.matches(e) for e in p_qty):
                continue
            clash = [e for e in p_qty if q.conflicts(e)]
            if clash:
                conflicts.append(f"says {q}, reference says {' / '.join(map(str, clash))}")
        # Sentence-level polarity is crude, so only trust a flip when the two
        # sentences are otherwise near-identical, or when the passage is the
        # one holding the claim's distinguishing words.
        if facts.is_negated(c_tokens) != facts.is_negated(p_tokens) and (
            passage is not evidence or p_cov >= SUPPORTED_AT
        ):
            side = "negates" if facts.is_negated(c_tokens) else "drops the negation in"
            conflicts.append(f"claim {side} the matching reference statement")
        if conflicts:
            return ClaimResult(claim.text, Verdict.CONTRADICTED, p_cov, passage.text, conflicts)

    # --- additions and overreach -----------------------------------------
    problems = []
    for q in c_qty:
        if not any(q.matches(e) for e in e_qty):
            problems.append(f"number not in reference passage: {q}")
    extra_absolutes = facts.absolutes(c_tokens) - facts.absolutes(e_tokens)
    if extra_absolutes:
        problems.append(f"stronger than reference: {', '.join(sorted(extra_absolutes))}")
    ref_hedges = facts.hedges(e_tokens)
    if ref_hedges and not facts.keeps_some_hedge(c_tokens):
        problems.append(f"drops the reference's qualifier: {', '.join(sorted(ref_hedges))}")
    unmatched = claim.stems - evidence.stems
    if coverage < SUPPORTED_AT or len(novel) > MAX_NOVEL_WORDS:
        problems.append(f"not in reference: {', '.join(_surface_words(claim, unmatched))}")

    verdict = Verdict.PARTIAL if problems else Verdict.SUPPORTED
    return ClaimResult(claim.text, verdict, coverage, evidence.text, problems)


def _check_required(required: list[str], claims: list[_Unit]) -> list[str]:
    """Return the required facts that no claim (or adjacent pair) states."""
    windows = _windows(claims)
    missing = []
    for fact in required:
        unit = _analyse(fold(fact))
        f_tokens = list(unit.tokens)
        f_qty = facts.quantities(f_tokens)
        covered = False
        for w in windows:
            if unit.stems and len(unit.stems & w.stems) / len(unit.stems) < REQUIRED_COVERED_AT:
                continue
            w_tokens = list(w.tokens)
            w_qty = facts.quantities(w_tokens)
            if not all(any(q.matches(e) for e in w_qty) for q in f_qty):
                continue
            if facts.is_negated(f_tokens) != facts.is_negated(w_tokens):
                continue
            covered = True
            break
        if not covered:
            missing.append(fact)
    return missing


def _validate(name: str, value: object, limit: int) -> str:
    if not isinstance(value, str):
        raise InputError(f"{name} must be text, got {type(value).__name__}")
    if len(value) > limit:
        raise InputError(f"{name} is {len(value):,} characters; the limit is {limit:,}")
    if "\x00" in value:
        raise InputError(f"{name} contains a NUL byte; is it a binary file?")
    return value


def check(reference: str, answer: str, required: list[str] | None = None) -> Report:
    """Check every claim in `answer` against `reference`.

    `required` is an optional list of facts the answer must state (for
    example "returns within 30 days"). Any that the answer leaves out are
    reported in `missing_required`.
    """
    reference = _validate("reference", reference, MAX_REFERENCE_CHARS)
    answer = _validate("answer", answer, MAX_ANSWER_CHARS)
    required = list(required or [])
    if len(required) > MAX_REQUIRED_FACTS:
        raise InputError(f"at most {MAX_REQUIRED_FACTS} required facts")
    for i, r in enumerate(required):
        _validate(f"required fact {i + 1}", r, MAX_ANSWER_CHARS)

    # Repeated sentences add nothing but cost; keep the first of each.
    sentences = list(dict.fromkeys(split_sentences(fold(reference))))
    ref_units = [_analyse(s) for s in sentences]
    if not any(u.stems for u in ref_units):
        raise InputError("reference has no usable text")
    index = _Index(ref_units)

    claim_units = [_analyse(s) for s in split_sentences(fold(answer))]
    if len(claim_units) > MAX_CLAIMS:
        raise InputError(f"answer has {len(claim_units):,} sentences; the limit is {MAX_CLAIMS}")
    cache: dict[str, ClaimResult] = {}
    results = []
    for c in claim_units:
        if c.text not in cache:
            cache[c.text] = _judge(c, index)
        results.append(cache[c.text])
    missing = _check_required([r for r in required if r.strip()], claim_units)
    return Report(_overall(results, missing), results, missing)


def _overall(results: list[ClaimResult], missing: list[str]) -> Overall:
    claims = [r for r in results if r.verdict is not Verdict.NOT_A_CLAIM]
    if not claims:
        return Overall.NO_CLAIMS
    verdicts = {r.verdict for r in claims}
    if all(r.coverage < OFF_TOPIC_BELOW for r in claims):
        return Overall.OFF_TOPIC
    if Verdict.CONTRADICTED in verdicts:
        return Overall.CONTRADICTED
    if verdicts == {Verdict.SUPPORTED}:
        return Overall.INCOMPLETE if missing else Overall.GROUNDED
    if Verdict.SUPPORTED not in verdicts:
        return Overall.UNGROUNDED
    return Overall.PARTIAL
