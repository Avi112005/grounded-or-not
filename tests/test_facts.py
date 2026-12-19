"""Unit tests for the pieces the verdicts depend on."""

import unittest

from grounded import facts
from grounded.text import split_sentences, stem, tokenize


def qty(text):
    return [str(q) for q in facts.quantities(tokenize(text))]


class TestQuantities(unittest.TestCase):
    def test_units_and_currency(self):
        self.assertEqual(qty("within 30 days"), ["within 30 days"])
        self.assertEqual(qty("a $6 fee"), ["$6"])
        self.assertEqual(qty("50 dollars"), ["$50"])
        self.assertEqual(qty("a 2.5% fee"), ["2.5%"])
        self.assertEqual(qty("$1,000 limit"), ["$1,000"])

    def test_business_days_are_not_days(self):
        self.assertEqual(qty("10 business days"), ["10 business days"])
        a, b = facts.quantities(tokenize("10 business days")) + facts.quantities(tokenize("10 days"))
        self.assertFalse(a.matches(b))

    def test_spelled_numbers_and_weeks(self):
        self.assertEqual(qty("two weeks"), ["14 days"])
        self.assertEqual(qty("twenty-one days"), ["21 days"])
        # A bare spelled number is a word, not a quantity.
        self.assertEqual(qty("one of our agents"), [])

    def test_ranges_share_their_unit(self):
        self.assertEqual(qty("5-7 business days"), ["5 business days", "7 business days"])
        self.assertEqual(qty("5 to 7 days"), ["5 days", "7 days"])

    def test_bounds(self):
        over, under = facts.quantities(tokenize("over $75")) + facts.quantities(tokenize("under $75"))
        self.assertTrue(over.conflicts(under))
        self.assertEqual(qty("no more than 3 items"), ["no more than 3 items"])
        self.assertEqual(qty("no later than 30 days"), ["no later than 30 days"])
        self.assertEqual(qty("at least $50"), ["at least $50"])

    def test_plain_number_is_compatible_with_a_bound(self):
        plain, bounded = facts.quantities(tokenize("30 days")) + facts.quantities(tokenize("within 30 days"))
        self.assertTrue(plain.matches(bounded))

    def test_absurd_number_matches_nothing(self):
        (q,) = facts.quantities(tokenize("9" * 400 + " days"))
        self.assertFalse(any(q.matches(r) for r in facts.quantities(tokenize("30 days"))))


class TestPolarityAndStrength(unittest.TestCase):
    def test_negation(self):
        self.assertTrue(facts.is_negated(tokenize("Sale items cannot be returned")))
        self.assertTrue(facts.is_negated(tokenize("Gift cards are non-refundable")))
        self.assertTrue(facts.is_negated(tokenize("Gift cards aren\u2019t refundable")))
        self.assertFalse(facts.is_negated(tokenize("Gift cards are refundable")))

    def test_bounding_no_is_not_negation(self):
        self.assertFalse(facts.is_negated(tokenize("no later than 30 days")))
        self.assertFalse(facts.is_negated(tokenize("not only shoes but bags")))

    def test_hedges_and_absolutes(self):
        self.assertEqual(facts.hedges(tokenize("Refunds may take up to 10 days")), {"may", "up to"})
        self.assertEqual(facts.absolutes(tokenize("free on all orders, always")), {"all", "always"})
        self.assertTrue(facts.keeps_some_hedge(tokenize("refunds can take 10 days")))
        self.assertFalse(facts.keeps_some_hedge(tokenize("refunds take 10 days")))


class TestText(unittest.TestCase):
    def test_stem_joins_inflections(self):
        for group in (
            ["refund", "refunds", "refunded", "refunding"],
            ["receive", "receives", "received", "receiving"],
            ["ship", "ships", "shipped", "shipping"],
            ["policy", "policies"],
        ):
            self.assertEqual(len({stem(w) for w in group}), 1, group)

    def test_stem_leaves_words_ending_in_ss_alone(self):
        self.assertEqual(stem("business"), "business")

    def test_sentence_split_keeps_decimals_and_abbreviations(self):
        text = "A fee of 2.5% applies, e.g. for exchanges. Refunds take 5 days!\n- Bullet one"
        self.assertEqual(
            split_sentences(text),
            ["A fee of 2.5% applies, e.g. for exchanges.", "Refunds take 5 days!", "Bullet one"],
        )


if __name__ == "__main__":
    unittest.main()
