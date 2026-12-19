# Grounded or not

[![tests](https://github.com/Avi112005/grounded-or-not/actions/workflows/tests.yml/badge.svg)](https://github.com/Avi112005/grounded-or-not/actions/workflows/tests.yml)

Give it a policy document and an AI assistant's answer. It splits the answer
into claims (sentences) and says, for each one, whether the policy backs it,
and quotes the policy sentence it used as evidence.

It uses deterministic checks and the Python standard library only. It makes no
network calls and has no dependencies, and the same input always gives the same output.

**Live demo:** https://avi112005.github.io/grounded-or-not/ runs these same
Python files in your browser (see [Live demo](#live-demo) below).

**On a policy it was never tuned on, it let 1 of 16 wrong claims through as
"supported" and flagged 2 of 8 true ones.** See [How good is it?](#how-good-is-it)

## Run it

```
python -m unittest
```

That runs 52 tests (7 of them are known failures, marked as such; see below)
in 10-20 seconds, most of it the worst-case input test. CI runs it on Python
3.9 to 3.13 on Linux, plus Windows.

Other commands:

```
python -m grounded cases -v                        # every example case, full report
python -m grounded eval                            # accuracy on hand-labelled claims
python -m grounded check -r cases/returns_policy.md --answer-text "Gift cards are refundable."
python -m grounded check -r policy.md -a answer.txt --require "Refunds may take up to 10 business days" --json --strict
```

`-a -` reads the answer from stdin. `--strict` exits 1 unless the answer is
fully grounded, so it can gate a pipeline. Bad input exits 2 with a one-line
`error:` message instead of a traceback.

## What the output looks like

```
VERDICT  contradicts_reference   (1 supported, 1 partially supported, 1 contradicted, 1 unsupported)

  [SUPPORTED   ] Unworn items can be returned within 30 days of delivery for a full refund.
                 evidence (100% overlap): "Unworn items can be returned within 30 days of delivery for a full refund."
  [PARTIAL     ] Refunds take 10 business days to appear after we receive the return.
                 evidence (100% overlap): "Refunds may take up to 10 business days to appear after we receive the return."
                 - drops the reference's qualifier: may, up to
  [CONTRADICTED] Sale items can be returned for a full refund.
                 evidence (60% overlap): "Sale items are final sale and cannot be returned or exchanged."
                 - claim drops the negation in the matching reference statement
  [UNSUPPORTED ] We also offer free alterations on all jackets.
                 evidence (25% overlap): "Return shipping is free for orders over $75."
                 - reference does not cover: offer, alterations, jackets
```

## How it decides

Word overlap can tell whether a claim is *about* the same thing as a policy
sentence. It cannot tell "30 days" from "60 days", "can" from "cannot", "over
$75" from "under $75", or "may take up to" from "takes". A confident wrong
answer usually differs from the policy in exactly those places, so the checker
pulls them out and compares them explicitly.

For each claim:

1. **Find evidence.** Pick the policy passage (one sentence, or two adjacent
   ones, because answers often fuse neighbouring sentences) that contains the
   largest share of the claim's content words. Words are lower-cased,
   stopwords dropped and lightly stemmed, so "refunded" and "refunds" match.
2. **Off the page?** If under 60% of the claim's words are in that passage,
   the verdict is **unsupported**.
3. **Contradicted?** Compare the claim with the passage:
   - numbers attached to the same unit (`30 days` vs `60 days`; weeks are
     folded into days; `business day` is kept separate from `day`)
   - the side of a bound (`over $75` vs `under $75`, `within` vs `after`)
   - polarity (`cannot`, `non-refundable`, `aren't`, but not `no later than`)

   It also checks the sentence that holds the claim's *distinguishing* word,
   even if another sentence overlaps more. "Sale items can be returned for a
   full refund" overlaps most with the general returns rule. The word "sale"
   only appears in "Sale items ... cannot be returned", and that sentence is
   the one that decides the verdict.
4. **Overreach?** The verdict is **partially supported** if the claim adds a
   number the passage lacks, uses an absolute the passage doesn't
   (`always`, `all`, `guaranteed`), drops a qualifier the passage has (`may`,
   `up to`), or uses more than one word that appears nowhere in the policy.
   Each reason is listed.
5. Otherwise the claim is **supported**.

Greetings like "Thanks for reaching out!" are marked `not_a_claim` and left
out of the verdict.

The answer-level verdict is one of `grounded`, `grounded_but_incomplete`
(everything said is supported but a `--require`d fact is missing),
`partially_grounded`, `contradicts_reference`, `ungrounded`, `off_topic`
(no claim shares even a quarter of its words with the policy) or
`no_claims`.

## The cases

All use [cases/returns_policy.md](cases/returns_policy.md), a fictional
returns policy. Each case file has a `why` field that explains it.

| Case | What it pins down | Answer verdict |
|---|---|---|
| [01_supported](cases/01_supported.json) | Close paraphrase; one claim fuses two policy sentences; greeting ignored | `grounded` |
| [02_unsupported](cases/02_unsupported.json) | Policy-sounding inventions (prepaid label, loyalty bonus) that reuse policy vocabulary | `ungrounded` |
| [03_in_between](cases/03_in_between.json) | One right, one with its "may ... up to" stripped, one invented | `partially_grounded` |
| [04_contradicts](cases/04_contradicts.json) | Wrong number, flipped sale-item rule, lost "non-" | `contradicts_reference` |
| [05_off_topic](cases/05_off_topic.json) | Password reset and jacket ratings; shares "sign" and "page" with the policy | `off_topic` |
| [06_omits_required](cases/06_omits_required.json) | True answer that leaves out the packaging rule and sale exclusion | `grounded_but_incomplete` |

The tests check the verdict for every claim, not only the answer-level one.

## How I checked it

- **[tests/test_cases.py](tests/test_cases.py)** runs each case as its own
  test, so a failure names the case and prints every claim's verdict and
  reasons.
- **[tests/test_facts.py](tests/test_facts.py)** tests the parts the verdicts
  rest on: number and unit parsing, ranges, bounds, negation, hedges and
  stemming.
- **[tests/test_safety.py](tests/test_safety.py)** feeds in hostile and broken
  input: oversized text, NUL bytes, invalid UTF-8, ANSI escape codes, a
  case file whose reference path tries `../`, and stdin used twice. It runs
  the real CLI in a subprocess and checks exit codes and that no traceback
  leaks out.
- **[tests/test_known_failures.py](tests/test_known_failures.py)** lists what
  the checker gets wrong. Each test asserts the *correct* verdict and is
  marked `expectedFailure`, so the gaps stay visible without turning the
  suite red. If someone fixes one, unittest reports an unexpected success.

Probing it with inputs I hadn't designed for turned up three real bugs, all
now fixed and tested:

- "Return shipping is free for orders **under** $75" was marked *supported*,
  because the number and unit matched. Bounds are now part of a quantity.
- `\x1b[31m` colour codes in an answer were read as the number 31.
  Control sequences are now stripped before matching.
- A 1 MB reference with a 100 KB answer took about 45 seconds. An inverted index, sentence
  de-duplication and tighter input limits bring the worst case I could
  build (every sentence sharing the same words) to about 5 seconds.

## How good is it?

The tests show it still does what it did. They don't show how often it's
right. For that, [eval/labelled_claims.json](eval/labelled_claims.json) holds
42 claims, each labelled by hand with the verdict a careful reviewer would
give.

- **Tuning (18 claims):** the returns-policy material the thresholds were
  developed against. Its scores flatter the checker.
- **Held-out (24 claims):** a second policy in a different domain,
  [a streaming subscription](eval/subscription_policy.md). It was written
  after the thresholds were frozen. The labels were written before the
  evaluator first ran, and nothing was changed after seeing the results.

The number that matters is how often a wrong claim is passed as
"supported". A false alarm costs a reviewer a few seconds; a false pass
sends a customer wrong information.

| `python -m grounded eval` | Held-out | Tuning |
|---|---|---|
| **Wrong claims passed as supported** | **1 / 16 (6%)** | 0 / 11 |
| True claims flagged (false alarms) | 2 / 8 (25%) | 3 / 7 |
| Contradictions labelled exactly "contradicted" | 7 / 12 | 5 / 6 |
| Exact verdict | 16 / 24 (67%) | 14 / 18 (78%) |

Held-out confusion matrix (rows: human label, columns: checker):

```
                       supp   part  contr  unsup
supported                 6      1      .      1
partially_supported       .      1      .      .
contradicted              1      4      7      .
unsupported               .      1      .      2
```

What that says:

- **The one harmful pass is a swapped term.** "Free trials convert to a
  paid *annual* plan" when the policy says *monthly*. Both words appear in
  the policy, and there's no number or negation to compare, so it looks
  fully supported. Number and negation checks can't see this kind of error.
- **Four contradictions come back as "partial", not "contradicted".**
  Examples: "available offline *forever*", "refund *at any time*". They are
  still flagged, so a person would see them; the label is just softer than
  it should be. Spotting them needs knowing that "any time" contradicts
  "within 14 days", which is reasoning, not matching.
- **The eval found a bug the tests didn't.** In "lasts *one week*", the
  number is parsed correctly (7 days), but "one" and "week" are also counted
  as words the policy never uses. That drags overlap to 60% and gives
  *partial*. I've left it unfixed on purpose: fixing it now would be tuning
  on the held-out set, and its numbers would stop meaning anything. It's
  pinned in the known-failure tests. The fix belongs with a fresh held-out
  set.

[tests/test_eval.py](tests/test_eval.py) keeps these as ceilings. A change
that lets more wrong claims through fails CI, even if every example case
still passes.

42 claims is small. These numbers tell you where it breaks, not how it
would score in production.

## Where it gets it wrong

These are the seven pinned known failures, plus the limits that follow from
the design:

- **Paraphrase.** "Send back clothes you haven't worn for a month" is true
  but shares almost no words with the policy, so it comes back
  *unsupported*. This is the biggest weakness: it produces false alarms, not
  false passes.
- **Negation scope.** Polarity is counted per sentence. In "If you are not
  happy, unworn items can be returned...", the `not` flips the sentence and
  the claim is wrongly marked *contradicted*.
- **Reasoning across sentences.** "Free return shipping on all orders" is
  false, because orders under $75 pay $6. The checker only notices that
  "all" is stronger than the policy and marks it *partial*, not
  *contradicted*.
- **A passage with several numbers.** If the evidence sentence contains both
  $75 and $6, a claim that swaps which rule each number belongs to still
  matches both.
- **Unit conversion.** It knows weeks are 7 days. It does not know that 48
  hours is 2 days.
- **Spelled-out numbers count twice** (found by the held-out eval). "One
  week" matches as 7 days but also counts as two unfamiliar words.
- **A swapped term from the same document** (found by the held-out eval).
  "Annual" in place of "monthly" passes as supported. This is the one
  harmful pass in the eval.
- **One claim per sentence.** "X and Y" is judged as one unit. A short
  invented clause on a long, true sentence can stay under the
  one-unfamiliar-word tolerance.
- **Numbers as identifiers.** "Plan 2" and "Plan 3" look the same to the
  evidence search, because numbers are compared after a passage is chosen,
  not used to choose it.
- **The thresholds (60% / 75% / 25%) were tuned on the returns policy
  alone.** Claim 2 of `02_unsupported` sits at 57% overlap, just under the
  on-topic line. The held-out eval is the check on that; a larger labelled
  set would move these numbers.

## One thing I'd change

I'd change how evidence is found and judged, and keep the fact checks.

Lexical overlap is the source of almost every failure above: paraphrase,
negation scope and reasoning across sentences. I'd keep the inverted index
to shortlist a few candidate passages, then run a small local NLI
(entailment) model over each (claim, passage) pair to get
supports / contradicts / neutral. I'd keep the deterministic number, bound
and polarity checks as a hard gate on top, because those are exactly where
models slip: an NLI model will happily call "60 days" and "30 days" close
enough. Before either step I'd split compound sentences into separate
clauses, so "X and Y" becomes two claims.

I'd judge the change with the same held-out harness, plus a fresh held-out
set, by one number above all: wrong claims passed as supported. The swapped
"annual"/"monthly" claim is the case to beat.

## Safety notes

The checker treats both texts as untrusted:

- **Size limits.** 500k characters of reference, 20k of answer, 400 claims.
  The CLI reads at most the limit from a file and never loads the rest.
- **No code execution from input.** No `eval`, pickle, shell or network.
  Case files are plain JSON.
- **Case files stay in their folder.** A case file's reference path must
  resolve inside the cases folder, after following symlinks.
- **Safe terminal output.** Control characters are stripped before printing,
  so an answer cannot inject escape sequences. JSON output is ASCII-escaped.
- **Regexes that can't blow up.** Every repeated group in a regex starts
  with a fixed character, so there is only one way to match and a crafted
  input can't make them backtrack catastrophically.

## Live demo

[index.html](index.html) is a single page that loads the real `grounded/`
package into [Pyodide](https://pyodide.org) (CPython compiled to
WebAssembly) and calls `check()` directly. It doesn't reimplement anything
in JavaScript, so the page and the tests can't drift apart. Each claim is
drawn as a thread to the policy line behind it:

- **solid:** supported
- **dotted:** partial
- **cut with an ×:** contradicted
- **loose end:** unsupported

Hovering a claim shows its overlap score against the real thresholds, the
evidence, and the reasons. "Write your own" checks any policy and answer.

To run it locally (`file://` won't work, because the page fetches the
Python files):

```
python -m http.server 8000
```

Then open http://localhost:8000.

It's hardened like the CLI:

- A strict Content-Security-Policy.
- The Pyodide script is pinned with Subresource Integrity.
- User text reaches the page only through `textContent` and reaches Python
  only as function arguments, never spliced into code.
- Nothing is sent anywhere.

`.nojekyll` is there because GitHub Pages would otherwise drop
`grounded/__init__.py`, since Jekyll skips files starting with `_`.

## Layout

```
grounded/
  text.py      normalising, sentence splitting, tokenising, stemming
  facts.py     numbers + units + bounds, negation, absolutes, hedges
  checker.py   evidence search, per-claim verdicts, required facts, limits
  cases.py     loading and running cases/*.json
  __main__.py  CLI
  evaluate.py  scoring against labelled claims
cases/         the policy and six example cases
eval/          held-out policy and 42 hand-labelled claims
tests/         the tests described above
.github/       CI: tests, cases and eval on Python 3.9-3.13
index.html     live demo page
demo/          its script and styles
```
