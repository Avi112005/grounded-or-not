"""The parts of a sentence where a confident wrong answer usually hides.

Word overlap tells us whether a claim is *about* the same thing as a passage.
It cannot tell "30 days" from "60 days", "can" from "cannot", or "may take up
to" from "takes". Those are pulled out here and compared explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .text import STOPWORDS, stem

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}
_SCALES = {"hundred": 100, "thousand": 1000}

_CURRENCY_SIGNS = {"$": "usd", "\u20ac": "eur", "\u00a3": "gbp", "\u20b9": "inr"}
_UNIT_WORDS = {
    "%": "percent", "percent": "percent",
    "dollar": "usd", "dollars": "usd", "usd": "usd",
    "euro": "eur", "euros": "eur", "eur": "eur",
    "pound": "gbp", "pounds": "gbp", "gbp": "gbp",
    "rupee": "inr", "rupees": "inr", "rs": "inr", "inr": "inr",
    "day": "day", "days": "day",
    "week": "week", "weeks": "week",
    "month": "month", "months": "month",
    "year": "year", "years": "year",
    "hour": "hour", "hours": "hour", "hr": "hour", "hrs": "hour",
    "minute": "minute", "minutes": "minute", "min": "minute", "mins": "minute",
    "st": "ordinal", "nd": "ordinal", "rd": "ordinal", "th": "ordinal",
}
# "14 business days" is not "14 days"; keep the qualifier in the unit.
_DAY_QUALIFIERS = {"business": "business_day", "working": "business_day", "calendar": "day"}
# Weeks are folded into days so "two weeks" and "14 days" compare equal.
_TO_DAYS = {"week": 7}
_RANGE_JOINERS = {"to", "or", "and"}

NEGATORS = frozenset({"not", "no", "never", "none", "nothing", "neither", "nor", "without", "non"})
# "no later than 30 days" bounds a number; it does not negate the sentence.
_NOT_NEGATION_AFTER_NO = frozenset({"later", "more", "less", "longer", "sooner", "earlier", "fewer"})

# Words that make a claim stronger than most policies ever are.
ABSOLUTES = frozenset(
    {"always", "guarantee", "guaranteed", "guarantees", "every", "all", "any",
     "anytime", "unlimited", "instantly", "immediately", "forever", "everything"}
)
# Words that make a policy statement conditional or approximate.
HEDGES = frozenset(
    {"may", "might", "could", "usually", "typically", "generally", "normally",
     "often", "sometimes", "possibly", "approximately", "roughly", "estimated"}
)
# A claim that uses any of these has kept *some* qualifier; we don't demand
# the exact same one.
_HEDGE_KEEPERS = HEDGES | {"can", "within", "eligible", "estimate"}


# Which side of the number a statement is about. "over $75" and "under $75"
# share a number and a unit and mean opposite things.
_ONE_WORD_BOUNDS = {
    "over": "min", "above": "min", "exceeding": "min", "after": "min", "beyond": "min",
    "minimum": "min", "min": "min",
    "under": "max", "below": "max", "within": "max", "before": "max",
    "maximum": "max", "max": "max",
}
_TWO_WORD_BOUNDS = {
    ("more", "than"): "min", ("greater", "than"): "min", ("at", "least"): "min",
    ("less", "than"): "max", ("fewer", "than"): "max", ("at", "most"): "max",
    ("up", "to"): "max", ("later", "than"): "min",
}
_BOUND_SYMBOL = {"min": "at least ", "max": "at most ", None: ""}
_CURRENCY_FORMAT = {"usd": "${}", "eur": "\u20ac{}", "gbp": "\u00a3{}", "inr": "\u20b9{}"}


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str | None
    bound: str | None = None  # "min", "max", or None for a plain number
    # The words the text used ("under", "no more than"). Display only: two
    # quantities with the same bound are equal however they were phrased.
    phrase: str | None = field(default=None, compare=False)

    def _same_value(self, other: "Quantity") -> bool:
        return self.value == other.value or abs(self.value - other.value) <= 1e-9

    def _opposite_bound(self, other: "Quantity") -> bool:
        return self.bound is not None and other.bound is not None and self.bound != other.bound

    def matches(self, other: "Quantity") -> bool:
        if not self._same_value(other) or self._opposite_bound(other):
            return False
        return self.unit is None or other.unit is None or self.unit == other.unit

    def conflicts(self, other: "Quantity") -> bool:
        """Same kind of thing, different number or opposite side of it."""
        if self.unit is None or self.unit != other.unit:
            return False
        return not self._same_value(other) or self._opposite_bound(other)

    def __str__(self) -> str:
        """Human form for reasons: "at most 30 days", "$75", "2.5%"."""
        if self.value == float("inf"):
            v = "<huge number>"
        else:
            v = f"{int(self.value):,}" if self.value.is_integer() else f"{self.value:g}"
        prefix = f"{self.phrase} " if self.phrase else _BOUND_SYMBOL[self.bound]
        if self.unit in _CURRENCY_FORMAT:
            return f"{prefix}{_CURRENCY_FORMAT[self.unit].format(v)}"
        if self.unit == "percent":
            return f"{prefix}{v}%"
        if not self.unit:
            return f"{prefix}{v}"
        unit = self.unit.replace("_", " ")
        if self.value != 1 and not unit.endswith("s"):
            unit += "s"
        return f"{prefix}{v} {unit}"


def _bound_before(tokens: list[str], start: int) -> tuple[str | None, str | None]:
    """Read 'over', 'up to', 'no more than' etc. just before tokens[start].

    Returns (direction, the words used).
    """
    if start >= 2:
        pair = (tokens[start - 2], tokens[start - 1])
        two = _TWO_WORD_BOUNDS.get(pair)
        if two:
            # "no more than 3" caps it; "no later than 30 days" too.
            if start >= 3 and tokens[start - 3] in ("no", "not"):
                return ("max" if two == "min" else "min"), " ".join((tokens[start - 3],) + pair)
            return two, " ".join(pair)
    if start >= 1 and tokens[start - 1] in _ONE_WORD_BOUNDS:
        return _ONE_WORD_BOUNDS[tokens[start - 1]], tokens[start - 1]
    return None, None


def _parse_number(tokens: list[str], i: int) -> tuple[float, int] | None:
    """Parse a number starting at tokens[i]. Returns (value, tokens consumed)."""
    tok = tokens[i]
    if tok[0].isdigit():
        if len(tok) > 24:  # absurd; keep it as a number that matches nothing
            return float("inf"), 1
        try:
            return float(tok.replace(",", "")), 1
        except ValueError:  # "1.2.3" style version strings
            return None
    if tok in _TENS:
        value = _TENS[tok]
        if i + 1 < len(tokens) and tokens[i + 1] in _UNITS and _UNITS[tokens[i + 1]] < 10:
            return float(value + _UNITS[tokens[i + 1]]), 2
        return float(value), 1
    if tok in _UNITS:
        value, used = _UNITS[tok], 1
        if i + 1 < len(tokens) and tokens[i + 1] in _SCALES:
            value, used = value * _SCALES[tokens[i + 1]], 2
        return float(value), used
    return None


def _unit_at(tokens: list[str], j: int) -> tuple[str | None, int]:
    """Read the unit that follows a number at tokens[j]. Returns (unit, width)."""
    if j >= len(tokens):
        return None, 0
    tok = tokens[j]
    if tok in _DAY_QUALIFIERS and j + 1 < len(tokens) and tokens[j + 1] in ("day", "days"):
        return _DAY_QUALIFIERS[tok], 2
    if tok in _UNIT_WORDS:
        return _UNIT_WORDS[tok], 1
    if tok.isalpha() and len(tok) > 2 and tok not in STOPWORDS:
        return stem(tok), 1
    return None, 0


def quantities(tokens: list[str]) -> list[Quantity]:
    """Every number in the token stream, with the unit it is attached to.

    Handles digits and spelled-out numbers, currency signs, "%", ranges
    ("5 to 7 business days" gives both ends the unit), and folds weeks into
    days. Unitless numbers keep unit=None and only match on value.
    """
    # value, unit, end index, spelled out?, bound
    found: list[tuple[float, str | None, int, bool, str | None]] = []
    i = 0
    while i < len(tokens):
        parsed = _parse_number(tokens, i)
        if parsed is None:
            i += 1
            continue
        value, used = parsed
        unit = _CURRENCY_SIGNS.get(tokens[i - 1]) if i > 0 else None
        bound, phrase = _bound_before(tokens, i - 1 if unit else i)
        end = i + used
        if unit is None:
            unit, width = _unit_at(tokens, end)
            end += width
        found.append((value, unit, end, not tokens[i][0].isdigit(), bound, phrase))
        i = i + used

    # A number immediately followed by another number (via "to"/"-") is a
    # range; the first end inherits the second end's unit.
    out: list[Quantity] = []
    for idx, (value, unit, end, spelled, bound, phrase) in enumerate(found):
        if unit is None and idx + 1 < len(found):
            nxt_start = end
            if nxt_start < len(tokens) and tokens[nxt_start] in _RANGE_JOINERS:
                nxt_start += 1
            nxt_value, nxt_unit = found[idx + 1][:2]
            parsed = _parse_number(tokens, nxt_start) if nxt_start < len(tokens) else None
            if parsed is not None and parsed[0] == nxt_value:
                unit = nxt_unit
        # "one of our agents" is not a quantity; "one week" is.
        if spelled and unit is None:
            continue
        if unit in _TO_DAYS:
            value, unit = value * _TO_DAYS[unit], "day"
        out.append(Quantity(value, unit, bound, phrase))
    return out


def negation_count(tokens: list[str]) -> int:
    count = 0
    for i, tok in enumerate(tokens):
        if tok not in NEGATORS:
            continue
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok == "no" and nxt in _NOT_NEGATION_AFTER_NO:
            continue
        if tok == "not" and nxt == "only":
            continue
        count += 1
    return count


def is_negated(tokens: list[str]) -> bool:
    """Sentence-level polarity: an odd number of negators flips it."""
    return negation_count(tokens) % 2 == 1


def absolutes(tokens: list[str]) -> set[str]:
    return {t for t in tokens if t in ABSOLUTES}


def hedges(tokens: list[str]) -> set[str]:
    found = {t for t in tokens if t in HEDGES}
    found.update("up to" for a, b in zip(tokens, tokens[1:]) if a == "up" and b == "to")
    return found


def keeps_some_hedge(tokens: list[str]) -> bool:
    if any(t in _HEDGE_KEEPERS for t in tokens):
        return True
    return any(a == "up" and b == "to" for a, b in zip(tokens, tokens[1:]))
