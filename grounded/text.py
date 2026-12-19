"""Text plumbing: normalisation, sentence splitting, tokenising, stemming.

Everything here is deterministic and stdlib-only. Every repeated group in
the regexes starts with a fixed character, so matching is unambiguous and
no input can make them backtrack badly.
"""

from __future__ import annotations

import re
import unicodedata

# Curly quotes and similar are folded by NFKC only partly, so map the usual
# offenders explicitly before anything else looks at the text.
_PUNCT_FOLD = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": " - ",
        "\u2212": "-",
        "\u00a0": " ",
    }
)

# Order matters: the specific irregular forms must run before the generic n't.
_CONTRACTIONS = [
    (re.compile(r"\bcan't\b", re.I), "can not"),
    (re.compile(r"\bcannot\b", re.I), "can not"),
    (re.compile(r"\bwon't\b", re.I), "will not"),
    (re.compile(r"\bshan't\b", re.I), "shall not"),
    (re.compile(r"\bain't\b", re.I), "is not"),
    (re.compile(r"n't\b", re.I), " not"),
    (re.compile(r"'ll\b", re.I), " will"),
    (re.compile(r"'re\b", re.I), " are"),
    (re.compile(r"'ve\b", re.I), " have"),
    (re.compile(r"'d\b", re.I), " would"),
    (re.compile(r"'m\b", re.I), " am"),
    (re.compile(r"'s\b", re.I), ""),
]

# C0 and C1 control characters, minus tab/newline. Used when echoing input
# back to a terminal so a crafted answer cannot smuggle escape sequences.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# ANSI CSI sequences (colours, cursor moves). Stripped whole so their
# parameters ("31m") don't turn into fake numbers.
_ANSI = re.compile(r"\x1b\[[0-9;?]{0,32}[ -/]{0,4}[@-~]")

STOPWORDS = frozenset(
    """
    a an the and or but if then than so as of at by for from in into on onto to
    with within without over under up down out off about above below between
    is are was were be been being am do does did done have has had having will
    would shall should can could may might must
    i me my mine we us our ours you your yours he him his she her hers it its
    they them their theirs this that these those there here who whom whose
    which what when where why how all any each every some such no nor not only
    own same too very just also again further once both few more most other
    s t don now please thank thanks hi hello yes ok okay get got
    never none nothing neither non
    """.split()
)

# Words that carry no policy content. A sentence made only of these (plus
# stopwords) is conversational filler, not a claim to check.
FILLER = frozenset(
    """
    happy glad help helps helping hope hopefully assist assistance question
    questions reach reaching welcome sorry great day further let know feel free
    anything else today wonderful certainly sure absolutely
    """.split()
)


def fold(text: str) -> str:
    """NFKC-normalise, fold typographic punctuation, drop control codes."""
    text = unicodedata.normalize("NFKC", text).translate(_PUNCT_FOLD)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL.sub("", _ANSI.sub("", text))


def normalize(text: str) -> str:
    """fold() plus contraction expansion. For matching only, not display."""
    text = fold(text)
    for pattern, repl in _CONTRACTIONS:
        text = pattern.sub(repl, text)
    return text


def sanitize_for_terminal(text: str) -> str:
    """Strip control characters so untrusted text is safe to print."""
    return _CONTROL.sub("", text)


# A sentence ends at . ! ? followed by whitespace, or at a newline. Decimal
# points ("2.5") and "e.g." survive because they are not followed by a space
# and a capital/line break respectively; abbreviations are handled below.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+|;\s+")
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d{1,3}[.)])\s+")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "approx.", "vs.", "no.", "dept.")


def split_sentences(text: str) -> list[str]:
    """Split into sentence-sized units, keeping bullets as their own units."""
    pieces = _SENTENCE_END.split(text)
    out: list[str] = []
    for piece in pieces:
        piece = _BULLET.sub("", piece).strip()
        if not piece:
            continue
        # Re-join a split that happened right after a known abbreviation.
        if out and out[-1].lower().endswith(_ABBREVIATIONS):
            out[-1] = f"{out[-1]} {piece}"
        else:
            out.append(piece)
    return out


_TOKEN = re.compile(r"[a-z]+|\d+(?:[.,]\d+)*|[$%\u20ac\u00a3\u20b9]")


def tokenize(text: str) -> list[str]:
    """Lowercase word, number and currency/percent-sign tokens."""
    return _TOKEN.findall(normalize(text).lower())


def stem(word: str) -> str:
    """A deliberately small suffix stripper.

    It only needs to make "refunds"/"refunded"/"refunding" meet, not to be a
    linguistically correct stemmer. Short words are left alone so "was",
    "bus" and "has" don't collapse into nonsense.
    """
    if len(word) <= 3 or not word.isalpha():
        return word
    base = word
    for suffix, min_len in (
        ("ements", 7),
        ("ement", 6),
        ("ments", 6),
        ("ment", 6),
        ("ingly", 7),
        ("edly", 6),
        ("ings", 6),
        ("able", 7),
        ("ing", 5),
        ("ies", 5),
        ("ied", 5),
        ("ly", 6),
        ("ed", 5),
        ("s", 4),
    ):
        if word.endswith(suffix) and len(word) >= min_len:
            if suffix == "s" and word.endswith(("ss", "us", "is")):
                break
            base = word[: -len(suffix)]
            if suffix in ("ies", "ied"):
                base += "i"
            # "shipping" -> "shipp" -> "ship"
            elif len(base) > 3 and base[-1] == base[-2] and base[-1] not in "lsz":
                base = base[:-1]
            break
    # Fold the endings that the suffixes above leave inconsistent:
    # receive/receives/received -> receiv, policy/policies -> polici.
    if len(base) > 4 and base.endswith("e"):
        base = base[:-1]
    elif len(base) > 4 and base.endswith("y"):
        base = base[:-1] + "i"
    return base


def content_stems(tokens: list[str]) -> set[str]:
    """Stems of the tokens that carry meaning (no stopwords, no numbers)."""
    return {stem(t) for t in tokens if t.isalpha() and t not in STOPWORDS and len(t) > 1}
