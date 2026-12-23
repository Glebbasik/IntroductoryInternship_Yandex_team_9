import csv
import tempfile
import unittest
from pathlib import Path

from src.analyzer.matcher_output import evaluate_matcher
from src.analyzer.matcher_output import select_gold_requests


class MatcherOutputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.gold_path = Path(self.temp.name) / "gold.csv"
        with self.gold_path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["left_id", "right_id", "expected_label", "reason"])
            writer.writerow(["https://a.test/", "https://b.test/", "duplicate", "test"])
            writer.writerow(["https://c.test/", "https://d.test/", "different_branch", "test"])
        self.cards = [
            {"card_id": i, "url": f"https://{letter}.test/"} for i, letter in enumerate("abcd", 1)
        ]
        self.requests = [
            {"left_id": a, "right_id": b, "left": self.cards[a - 1], "right": self.cards[b - 1]}
            for a, b in ((1, 2), (3, 4))
        ]

    def test_map_labels_ids_and_prompt_controls(self):
        report = evaluate_matcher(
            self.gold_path, self.cards, self.requests,
            [
                {"left_id": 2, "right_id": 1, "label": "same_location"},
                {"left_id": 3, "right_id": 4, "label": "unclear"},
            ],
            [[1, 2], [3, 4]],
            prompt_controls=[("https://a.test/", "https://b.test/")],
        )
        self.assertEqual(report["metrics"]["classification_accuracy"]["ratio"], 0.5)
        self.assertEqual(report["metrics"]["uncertain_answers"]["ratio"], 0.5)
        self.assertEqual(report["metrics"]["false_merges"]["ratio"], 1)
        error = next(e for e in report["errors"] if e["stage"] == "classification")
        self.assertEqual(error["actual"], "uncertain")
        self.assertEqual(error["model_label"], "unclear")
        self.assertEqual(error["left_id"], "https://c.test/")
        separate = report["without_prompt_controls"]
        self.assertEqual(separate["excluded_gold_pairs"], 1)
        self.assertEqual(separate["metrics"]["classification_accuracy"]["ratio"], 0)

    def test_error_is_not_unclear(self):
        report = evaluate_matcher(
            self.gold_path, self.cards, self.requests,
            [{"left_id": 1, "right_id": 2, "label": None, "error": "timeout"}],
        )
        self.assertEqual(report["metrics"]["uncertain_answers"]["denominator"], 0)
        self.assertEqual(report["unanswered"][0]["model_error"], "timeout")

    def test_reject_stale_candidates(self):
        requests = [
            {**self.requests[0], "left": {"card_id": 1, "url": "https://old.test/"}},
            self.requests[1],
        ]
        with self.assertRaises(ValueError):
            evaluate_matcher(self.gold_path, self.cards, requests)

    def test_select_only_gold(self):
        requests = [
            *self.requests,
            {"left_id": 1, "right_id": 3, "left": self.cards[0], "right": self.cards[2]},
        ]
        self.assertEqual(select_gold_requests(self.gold_path, requests), self.requests)


if __name__ == "__main__":
    unittest.main()
