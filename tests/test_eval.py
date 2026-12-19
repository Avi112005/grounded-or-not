"""Guards on the labelled evaluation (eval/labelled_claims.json).

The ceilings below are the numbers from the first run, recorded before any
change was made in response to it. They are regression guards: a change that
lets more wrong claims through as "supported" fails here even if every
example case still passes.
"""

import json
import tempfile
import unittest
from pathlib import Path

from grounded import evaluate

EVAL_FILE = Path(__file__).resolve().parent.parent / "eval" / "labelled_claims.json"

# From the first run (see README, "How good is it?").
MAX_HARMFUL_PASSES = {"tune": 0, "heldout": 1}
MAX_FALSE_ALARMS = {"tune": 3, "heldout": 2}


class TestLabelledEval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        items, policies = evaluate.load(EVAL_FILE)
        cls.items = items
        cls.scores = evaluate.run(items, policies)

    def test_both_splits_are_populated(self):
        self.assertGreaterEqual(self.scores["tune"].n, 15)
        self.assertGreaterEqual(self.scores["heldout"].n, 20)

    def test_heldout_uses_a_policy_the_tuning_set_never_saw(self):
        tune = {i.policy for i in self.items if i.split == "tune"}
        held = {i.policy for i in self.items if i.split == "heldout"}
        self.assertFalse(tune & held)

    def test_harmful_passes_do_not_increase(self):
        for split, ceiling in MAX_HARMFUL_PASSES.items():
            with self.subTest(split=split):
                self.assertLessEqual(len(self.scores[split].harmful_passes), ceiling,
                                     self.scores[split].harmful_passes)

    def test_false_alarms_do_not_increase(self):
        for split, ceiling in MAX_FALSE_ALARMS.items():
            with self.subTest(split=split):
                self.assertLessEqual(len(self.scores[split].false_alarms), ceiling,
                                     self.scores[split].false_alarms)

    def test_render_and_json_agree(self):
        score = self.scores["heldout"]
        data = score.to_dict()
        self.assertEqual(data["harmful_passes"], score.harmful_passes)
        self.assertIn("harmful passes", evaluate.render(score, "x"))


class TestEvalFileSafety(unittest.TestCase):
    def _write(self, directory, body):
        evdir = Path(directory) / "eval"
        evdir.mkdir()
        path = evdir / "labels.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def test_policy_path_cannot_escape_the_project(self):
        with tempfile.TemporaryDirectory() as d:
            body = {"policies": {"p": "../../outside.md"}, "items": []}
            with self.assertRaisesRegex(evaluate.EvalError, "escapes"):
                evaluate.load(self._write(d, body))

    def test_bad_labels_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "eval").mkdir()
            (Path(d) / "eval" / "p.md").write_text("Gift cards are non-refundable.", encoding="utf-8")
            path = Path(d) / "eval" / "labels.json"
            for item in (
                {"id": "a", "split": "tune", "policy": "p", "label": "maybe", "claim": "x"},
                {"id": "a", "split": "test", "policy": "p", "label": "supported", "claim": "x"},
                {"id": "a", "split": "tune", "policy": "nope", "label": "supported", "claim": "x"},
            ):
                path.write_text(json.dumps({"policies": {"p": "p.md"}, "items": [item]}), encoding="utf-8")
                with self.assertRaises(evaluate.EvalError):
                    evaluate.load(path)


if __name__ == "__main__":
    unittest.main()
