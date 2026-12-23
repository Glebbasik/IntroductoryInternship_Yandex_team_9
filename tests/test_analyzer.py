import unittest
from pathlib import Path

from src.analyzer import evaluate, load_gold


def gold_pair(left, right, label):
    return {"left_id": left, "right_id": right, "expected_label": label, "reason": "test"}


def pair(left, right, **extra):
    return {"left_id": left, "right_id": right, **extra}


class AnalyzerTests(unittest.TestCase):
    def test_errors_on_different_stages(self):
        gold = [
            gold_pair("A", "B", "duplicate"),  # missed candidate
            gold_pair("C", "D", "different_branch"),  # false merge
            gold_pair("E", "F", "duplicate"),  # model error
            gold_pair("G", "H", "uncertain"),
            gold_pair("I", "J", "duplicate"),  # correct
        ]
        pairs = [pair("D", "C"), pair("E", "F"), pair("G", "H"), pair("I", "J")]
        decisions = [
            pair("C", "D", label="different_branch"),
            pair("E", "F", label="different_company"),
            pair("G", "H", label="uncertain"),
            pair("I", "J", label="duplicate"),
        ]
        report = evaluate(
            gold, pairs, decisions,
            [["A"], ["B"], ["C", "D"], ["E"], ["F"], ["G"], ["H"], ["I", "J"]],
        )
        self.assertEqual(report["metrics"]["duplicate_candidate_recall"]["numerator"], 2)
        self.assertEqual(report["metrics"]["duplicate_candidate_recall"]["denominator"], 3)
        self.assertEqual(report["metrics"]["classification_accuracy"]["ratio"], 2 / 3)
        self.assertEqual(report["metrics"]["uncertain_answers"]["ratio"], 1 / 4)
        self.assertEqual(report["metrics"]["false_merges"]["ratio"], 1)
        self.assertEqual(report["metrics"]["missed_duplicates"]["ratio"], 2 / 3)
        errors = {(e["stage"], e["left_id"], e["right_id"]) for e in report["errors"]}
        self.assertIn(("candidate_selection", "A", "B"), errors)
        self.assertIn(("classification", "E", "F"), errors)
        self.assertIn(("components", "C", "D"), errors)
        self.assertEqual(len(report["ambiguous"]), 1)

    def test_none_is_not_uncertain(self):
        report = evaluate(
            [gold_pair("A", "B", "duplicate")],
            [pair("A", "B")],
            [pair("A", "B", label=None)],
        )
        self.assertEqual(report["counts"]["unanswered_gold_candidates"], 1)
        self.assertEqual(report["metrics"]["uncertain_answers"]["display"], "нет данных")
        self.assertEqual(report["errors"], [])

    def test_empty_and_unavailable_stages(self):
        report = evaluate([], [])
        self.assertTrue(all(m["display"] == "нет данных" for m in report["metrics"].values()))
        self.assertFalse(report["stages"]["classification_available"])
        self.assertFalse(report["stages"]["components_available"])

    def test_incomplete_components_are_not_assumed_singletons(self):
        report = evaluate([gold_pair("A", "B", "duplicate")], [], [], [["A"]])
        self.assertEqual(report["metrics"]["missed_duplicates"]["display"], "нет данных")
        self.assertEqual(report["counts"]["uncheckable_component_pairs"], 1)

    def test_real_gold_fixture(self):
        path = Path(__file__).parent / "fixtures" / "gold.csv"
        gold = load_gold(path)
        self.assertGreaterEqual(len(gold), 15)
        self.assertEqual(
            {row["expected_label"] for row in gold},
            {"duplicate", "different_branch", "different_company", "uncertain"},
        )

    def test_unknown_gold_id_fails_validation(self):
        path = Path(__file__).parent / "fixtures" / "gold.csv"
        with self.assertRaises(ValueError):
            load_gold(path, {"not-a-real-id"})


if __name__ == "__main__":
    unittest.main()
