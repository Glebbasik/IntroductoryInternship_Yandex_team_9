"""End-to-end replay, without Ollama or a catalog API."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_matching


class MatchingPipelineTests(unittest.TestCase):
    def setUp(self):
        cleanup = tempfile.TemporaryDirectory()
        self.addCleanup(cleanup.cleanup)
        self.root = Path(cleanup.name)
        self.source = self.root / "cards.csv"
        self.saved = self.root / "saved.jsonl"
        self.gold = self.root / "gold.csv"
        self.output = self.root / "processed"
        self.report = self.root / "report.md"
        self.urls = [f"https://example.test/{n}" for n in range(1, 5)]

        with self.source.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow([
                "company_id", "название", "собственный домен", "адрес точки", "город",
                "график", "услуги", "URL", "дата", "источник",
            ])
            for i, address in enumerate(
                ["ул. Марата, 5", "улица Марата, 5", "ул. Некрасова, 8", ""]
            ):
                writer.writerow([
                    "c01", "Example Fitness, фитнес-клуб", "example.test", address,
                    "Санкт-Петербург", "", "", self.urls[i], "", "2gis",
                ])

        labels = [(0, 1, "same_location"), (0, 2, "different_branch"), (1, 3, "unclear")]
        self.saved.write_text("".join(
            json.dumps({"left_id": self.urls[a], "right_id": self.urls[b], "label": label}) + "\n"
            for a, b, label in labels
        ), encoding="utf-8")

        with self.gold.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["left_id", "right_id", "expected_label", "reason"])
            for a, b, label in [(0, 1, "duplicate"), (0, 2, "different_branch"), (1, 3, "uncertain")]:
                writer.writerow([self.urls[a], self.urls[b], label, "Контрольный пример"])

    def args(self, path):
        return [
            "--csv", str(self.source), "--output", str(self.output),
            "--report", str(self.report), "--gold", str(self.gold),
            "--decisions", str(path),
        ]

    def test_replay_reproduces_components_and_preserves_input(self):
        original = self.saved.read_bytes()
        with patch.object(run_matching, "classify_pairs", side_effect=AssertionError("Model called")):
            self.assertEqual(run_matching.main(self.args(self.saved)), 0)
            self.assertEqual(self.saved.read_bytes(), original)
            decisions = self.output / "decisions.jsonl"
            self.assertEqual(decisions.read_bytes(), original)

            expected_groups = (self.output / "components.csv").read_bytes()
            mtime = decisions.stat().st_mtime_ns
            self.assertEqual(run_matching.main(self.args(decisions)), 0)
            self.assertEqual(decisions.read_bytes(), original)
            self.assertEqual(decisions.stat().st_mtime_ns, mtime)
            self.assertEqual((self.output / "components.csv").read_bytes(), expected_groups)

        with (self.output / "components.csv").open(encoding="utf-8", newline="") as file:
            groups = list(csv.DictReader(file))
        self.assertEqual(len(groups), 4)
        self.assertEqual(len({row["component_id"] for row in groups}), 3)
        self.assertEqual({row["card_id"] for row in groups}, set(self.urls))
        ids = {row["card_id"]: row["component_id"] for row in groups}
        self.assertEqual(ids[self.urls[0]], ids[self.urls[1]])
        self.assertNotEqual(ids[self.urls[0]], ids[self.urls[2]])
        links = json.loads((self.output / "graph_links.json").read_text(encoding="utf-8"))
        self.assertEqual(links, {
            "same_branch": [{"left_id": self.urls[0], "right_id": self.urls[1], "label": "same_branch"}],
            "different_branch": [
                {"left_id": self.urls[0], "right_id": self.urls[2], "label": "different_branch"}
            ],
            "different_company": [],
        })
        snapshot = json.loads((self.output / "dashboard_data.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["details"]["graph_links"], links)

        report = self.report.read_text(encoding="utf-8")
        for heading in (
            "Повторный показ", "Подтверждённый разметкой дубль", "Разные филиалы",
            "Спорная пара", "Непроверенные пары", "Оценка качества",
        ):
            self.assertIn(heading, report)
        self.assertIn("| Карточки | 4 |", report)
        for url in self.urls:
            self.assertIn(url, report)
        self.assertTrue((self.output / "unverified.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((self.output / "evaluation.json").read_text(
            encoding="utf-8"
        ))["metrics"]["classification_accuracy"]["ratio"], 1)

    def test_live_startup_failure_preserves_previous_results(self):
        from src.matcher.model import ModelError

        self.assertEqual(run_matching.main(self.args(self.saved)), 0)
        previous = {p: p.read_bytes() for p in [*self.output.iterdir(), self.report]}
        with patch("src.matcher.model.check_model", side_effect=ModelError("offline")):
            self.assertEqual(run_matching.main(self.args(self.saved)[:-2] + ["--live"]), 1)
        for path, data in previous.items():
            self.assertEqual(path.read_bytes(), data)

    def test_incomplete_run_keeps_both_files(self):
        self.output.mkdir()
        target = self.output / "decisions.jsonl"
        target.write_bytes(self.saved.read_bytes())

        def incomplete(cards, pairs, path):
            run_matching.write_jsonl(path, [{**pairs[0], "label": "uncertain", "error": "timeout"}])

        with patch.object(run_matching, "classify_pairs", side_effect=incomplete):
            self.assertEqual(run_matching.main(self.args(self.saved)[:-2] + ["--live"]), 1)
        self.assertEqual(target.read_bytes(), self.saved.read_bytes())
        partial = self.output / "decisions.partial.jsonl"
        self.assertEqual(json.loads(partial.read_text(encoding="utf-8"))["error"], "timeout")
        self.assertIn(partial.name, self.report.read_text(encoding="utf-8"))
        snapshot = json.loads((self.output / "dashboard_data.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["summary"]["status"], "partial")
        self.assertEqual(snapshot["summary"]["model_errors"], 1)
        self.assertEqual(snapshot["summary"]["decisions_after_address_checks"], {})
        self.assertEqual(len(snapshot["details"]["decisions"]), 1)
        self.assertTrue((self.output / "report.html").is_file())

    def test_live_uses_classifier_adapter(self):
        def fake_classifier(cards, pairs, target):
            self.assertEqual(len(cards), 4)
            rows = []
            for pair in pairs:
                pair_ids = {pair["left_id"], pair["right_id"]}
                if pair_ids == {self.urls[0], self.urls[1]}:
                    label = "same_branch"
                elif self.urls[3] in pair_ids:
                    label = "uncertain"
                else:
                    label = "different_branch"
                rows.append({**pair, "label": label, "reason": "Тестовое объяснение"})
            run_matching.write_jsonl(target, rows)

        with patch.object(run_matching, "classify_pairs", side_effect=fake_classifier) as classifier:
            status = run_matching.main([
                "--csv", str(self.source), "--output", str(self.output),
                "--report", str(self.report), "--gold", str(self.gold), "--live",
            ])
        self.assertEqual(status, 0)
        classifier.assert_called_once()
        report = self.report.read_text(encoding="utf-8")
        self.assertIn("режим --live", report)
        self.assertIn("Тестовое объяснение", report)

    def test_technical_uncertain_not_counted_as_answer(self):
        rows = [json.loads(line) for line in self.saved.read_text(encoding="utf-8").splitlines()]
        rows[0].update(label="uncertain", reason="Техническая ошибка: timeout")
        run_matching.write_jsonl(self.saved, rows)
        with patch.object(run_matching, "classify_pairs", side_effect=AssertionError("Model called")):
            self.assertEqual(run_matching.main(self.args(self.saved)), 0)
        report = self.report.read_text(encoding="utf-8")
        self.assertIn("| Ответы модели | 2 |", report)
        self.assertIn("| Технические ошибки | 1 |", report)
        unverified = [json.loads(line) for line in
                      (self.output / "unverified.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(row["reason"] == "model_error" for row in unverified))
        metrics = json.loads((self.output / "evaluation.json").read_text(encoding="utf-8"))
        self.assertEqual(metrics["metrics"]["uncertain_answers"]["denominator"], 2)
        self.assertEqual(metrics["metrics"]["uncertain_answers"]["numerator"], 1)

    def test_replay_adapts_numeric_ids_without_overwriting_fixture(self):
        rows = [json.loads(line) for line in self.saved.read_text(encoding="utf-8").splitlines()]
        for row in rows:
            row["left_id"] = self.urls.index(row["left_id"]) + 1
            row["right_id"] = self.urls.index(row["right_id"]) + 1
        run_matching.write_jsonl(self.saved, rows)
        original = self.saved.read_bytes()

        with patch.object(run_matching, "classify_pairs", side_effect=AssertionError("Model called")):
            self.assertEqual(run_matching.main(self.args(self.saved)), 0)
            self.assertEqual(self.saved.read_bytes(), original)
            target = self.output / "decisions.jsonl"
            result = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(result[0]["left_id"], self.urls[0])
            self.assertEqual(result[0]["right_id"], self.urls[1])
            self.assertEqual(result[0]["source_ids"], {"left_id": 1, "right_id": 2})
            before = target.read_bytes()
            groups = (self.output / "components.csv").read_bytes()
            self.assertEqual(run_matching.main(self.args(target)), 0)
            self.assertEqual(target.read_bytes(), before)
            self.assertEqual((self.output / "components.csv").read_bytes(), groups)

    def test_unknown_id_is_rejected_before_outputs(self):
        self.saved.write_text(json.dumps({
            "left_id": "https://unknown.test/", "right_id": self.urls[1],
            "label": "same_location",
        }), encoding="utf-8")
        original = self.saved.read_bytes()
        with self.assertRaises(ValueError):
            run_matching.main(self.args(self.saved))
        self.assertEqual(self.saved.read_bytes(), original)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
