"""Where the checker is wrong today, written as the test it *should* pass.

Each test asserts the correct verdict and is marked expectedFailure, so the
suite stays green while the gap stays visible. If a change fixes one, the
run reports an "unexpected success" and the marker should come off.
"""

import unittest
from pathlib import Path

from grounded import check

ROOT = Path(__file__).resolve().parent.parent
REF = (ROOT / "cases" / "returns_policy.md").read_text(encoding="utf-8")


def verdicts(answer):
    return [c.verdict.value for c in check(REF, answer).claims]


class KnownFailures(unittest.TestCase):
    @unittest.expectedFailure
    def test_paraphrase_with_no_shared_words(self):
        # True to the policy, but shares almost no words with it, so it reads
        # as unsupported (and even off topic). Lexical overlap can't see this.
        answer = "You can send back clothes you have not worn for a month after they arrive and get all your money back."
        self.assertEqual(verdicts(answer), ["supported"])

    @unittest.expectedFailure
    def test_negation_inside_a_condition(self):
        # "not" belongs to "if you are not happy", not to the policy statement,
        # but polarity is counted per sentence, so this is called a contradiction.
        answer = "If you are not happy, unworn items can be returned within 30 days of delivery for a full refund."
        self.assertEqual(verdicts(answer), ["supported"])

    @unittest.expectedFailure
    def test_overgeneralisation_is_a_contradiction(self):
        # The policy charges $6 on orders under $75, so "free on all orders" is
        # false. Seeing that needs reasoning across two sentences; the checker
        # only notices that "all" is stronger than the reference.
        answer = "Return shipping is free on all orders."
        self.assertEqual(verdicts(answer), ["contradicted"])

    @unittest.expectedFailure
    def test_equivalent_units(self):
        # 48 hours is 2 days. Hours and days are not converted, so this is
        # flagged as a number the policy never states.
        answer = "Items damaged in transit must be reported within 2 days of delivery, with a photo of the damage."
        self.assertEqual(verdicts(answer), ["supported"])

    @unittest.expectedFailure
    def test_number_attached_to_the_wrong_rule(self):
        # The passage that best matches this claim holds both "$75" and "$6".
        # The claim's $6 matches, so swapping which number belongs to which
        # rule goes unnoticed.
        answer = "For orders under $6, a $75 return shipping fee is deducted from the refund."
        self.assertEqual(verdicts(answer), ["contradicted"])


    # The two below were found by the held-out evaluation and deliberately
    # left unfixed, so the held-out numbers stay honest.

    @unittest.expectedFailure
    def test_spelled_out_numbers_count_as_unknown_words(self):
        # "one week" is parsed as 7 days and matches, but "one" and "week"
        # are also counted as words the policy never uses, which drags the
        # overlap down to 60%: partial instead of supported.
        ref = (ROOT / "eval" / "subscription_policy.md").read_text(encoding="utf-8")
        report = check(ref, "Your free trial lasts one week.")
        self.assertEqual([c.verdict.value for c in report.claims], ["supported"])

    @unittest.expectedFailure
    def test_swapped_term_from_the_same_document(self):
        # "annual" instead of "monthly": both words appear in the policy and
        # there is no number or negation to compare, so it passes as supported.
        # This is the one harmful pass on the held-out set.
        ref = (ROOT / "eval" / "subscription_policy.md").read_text(encoding="utf-8")
        report = check(ref, "Free trials convert to a paid annual plan unless cancelled.")
        self.assertEqual([c.verdict.value for c in report.claims], ["contradicted"])


if __name__ == "__main__":
    unittest.main()
