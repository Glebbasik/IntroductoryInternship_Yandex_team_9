"""Защита от смешения разных прогонов и неподтверждённых перепроверок."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.dataset.recheck import FIELDS, compare_rows, summarize
from src.dataset.snapshots import archive_run, prepare_dataset, read_json, write_json


def card(uid):
    return {"card_id": uid, "url": uid, "source": "official_website", "raw": {}, "norm": {}}


class DatasetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_split_is_independent_of_input_order_and_reports_shortfall(self):
        files = self.root / "one.json", self.root / "two.json"
        cards = [card(f"https://x.test/{n}") for n in range(12)]
        write_json(files[0], cards)
        write_json(files[1], cards[::-1])
        for index, path in enumerate(files):
            dest = self.root / str(index)
            info = prepare_dataset(path, dest, seed=4, sizes=[5, 30], old_size=7, minimum=20)
            ordered = read_json(dest / "cards.json")
            self.assertEqual(read_json(dest / "cards_5.json"), ordered[:5])
            self.assertEqual(read_json(dest / "old_cards.json") + read_json(dest / "new_cards.json"), ordered)
            self.assertEqual(info["unavailable_sizes"], [30])
            self.assertEqual(info["shortfall"], 8)
        self.assertEqual(read_json(self.root / "0/cards.json"), read_json(self.root / "1/cards.json"))

    def test_unknown_initial_ids_prevent_publication(self):
        source = self.root / "cards.json"
        write_json(source, [card("a"), card("b")])
        target = self.root / "split"
        with self.assertRaisesRegex(ValueError, "неизвестные ID"):
            prepare_dataset(source, target, seed=42, sizes=[1], old_size=1,
                            minimum=2, initial_ids={"missing"})
        self.assertFalse(target.exists())

    def test_snapshot_rejects_different_requests(self):
        a, b = card("https://x.test/a"), card("https://x.test/b")
        summary = {"status": "complete", "cards": 2, "sources": {"official_website": 2},
                   "candidate_pairs": 1, "gold_available": 0, "model": "local",
                   "model_errors": 0, "decisions_after_address_checks": {"uncertain": 1}}
        write_json(self.root / "summary.json", summary)
        write_json(self.root / "matcher_report.json", {"counts": {"candidate_pairs": 1, "gold_pairs": 0}})
        (self.root / "results.txt").write_text(json.dumps(summary), encoding="utf-8")
        source = self.root / "cards.json"
        write_json(source, [a, b])
        request = {"left_id": a["card_id"], "right_id": b["card_id"], "left": a, "right": b}
        pairs, decisions = self.root / "pairs.jsonl", self.root / "answers.jsonl"
        answer = {**request, "model": "local", "label": "uncertain"}
        decisions.write_text(json.dumps(answer) + "\n", encoding="utf-8")
        pairs.write_text(json.dumps(request) + "\n", encoding="utf-8")
        kwargs = dict(cards=source, candidates=pairs, decisions=decisions)
        manifest = archive_run(self.root, self.root / "valid", **kwargs)
        self.assertEqual(manifest["status"], "input_and_decisions_verified")
        a["raw"] = {"address": "другой адрес"}
        write_json(source, [a, b])
        with self.assertRaisesRegex(ValueError, "отличается от входа"):
            archive_run(self.root, self.root / "invalid", **kwargs)
        self.assertFalse((self.root / "invalid").exists())
        with self.assertRaisesRegex(ValueError, "отличается от входа"):
            archive_run(self.root, self.root / "no_answers", cards=source, candidates=pairs)
        self.assertFalse((self.root / "no_answers").exists())

    def test_only_confirmed_observations_in_the_window_are_counted(self):
        baseline = []
        for number in range(4):
            uid = f"https://x.test/{number}"
            baseline.append({
                "card_id": uid, "url": uid, "source": "2gis", "baseline_date": "2026-12-01",
                "from_date": "2026-12-11", "to_date": "2026-12-15",
                **dict.fromkeys(FIELDS, "до"),
            })
        observations = [
            {**row, "status": state, "checked_at": day, "evidence": "файл наблюдения",
             "reason": "результат проверки", "address": "после"}
            for row, state, day in zip(baseline, ("available", "error", "available", "unavailable"),
                                      ("2026-12-11", "2026-12-12", "2026-12-16", "2026-12-15"))
        ]
        report = summarize(compare_rows(baseline, observations, date(2026, 12, 24)))
        self.assertEqual(report["confirmed_in_window"], 2)
        self.assertEqual(report["unavailable_in_window"], 1)
        self.assertEqual(report["field_counts_in_window"]["address"], {"changed": 1})
        self.assertEqual(report["windows"], {"in_window": 3, "out_of_window": 1})
