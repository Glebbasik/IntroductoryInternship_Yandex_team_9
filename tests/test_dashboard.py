"""Regression tests for portable reports and the separation of matching runs."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.run_dashboard import main, publish_example, example_snapshot
from scripts.sync_final_dashboards import EXAMPLES, publish, read_snapshot
from src.dashboard.builder import write_dashboard


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "report.html"
        spb = Path(__file__).resolve().parents[1] / "examples" / "spb"
        self.summary = spb / "summary.json"
        self.evaluation = spb / "matcher_report.json"

    def test_summary_and_evaluation(self):
        main(["--summary", str(self.summary), "--evaluation", str(self.evaluation),
              "--output", str(self.output)])
        html = self.output.read_text(encoding="utf-8")
        content = html.split('<script id="snapshot" type="application/json">')[1].split("</script>")[0]
        data = json.loads(content)
        self.assertEqual(data["summary"]["cards"], 1007)
        self.assertEqual(data["evaluation"]["counts"]["gold_pairs"], 11)
        self.assertNotIn("details", data)
        self.assertNotIn("<script src=", html)
        self.assertNotIn('rel="stylesheet"', html)

    def test_local_examples_match_generated_reports(self):
        for name, folder in EXAMPLES.items():
            with self.subTest(example=name):
                original = Path("examples") / name / "report.html"
                saved = read_snapshot(original)
                generated = self.root / name
                snapshot = example_snapshot(name)
                publish_example(snapshot, generated)
                # У сохранённых HTML свой шаблон и замер времени. Сравниваем весь
                # расчёт, включая предыдущие решения, связи, группы и очередь.
                self.assertEqual(read_snapshot(generated / "report.html"), snapshot)
                self.assertEqual(snapshot["details"], saved["details"])
                self.assertEqual(snapshot["evaluation"], saved["evaluation"])
                for key, value in saved["summary"].items():
                    if key != "seconds_through_graph_this_run":
                        self.assertEqual(snapshot["summary"][key], value, key)
                for filename in ("matcher_report.json", "decisions.jsonl"):
                    self.assertEqual((generated / filename).read_bytes(),
                                     (Path("final_dashboards") / folder / filename).read_bytes())
                self.assertEqual(snapshot["summary"]["mode"], "local")
                self.assertEqual(snapshot["summary"]["model_errors"], 0)
                self.assertEqual(len(snapshot["details"]["decisions"]), snapshot["summary"]["candidate_pairs"])

    def test_final_dashboards_match_saved_examples(self):
        for name, folder in (("spb", "spb_1007"), ("replay", "spb_146")):
            with self.subTest(example=name):
                source = Path("examples") / name / "report.html"
                target = Path("final_dashboards") / folder
                saved = read_snapshot(source)
                self.assertEqual(source.read_bytes(), (target / "report.html").read_bytes())
                self.assertEqual(json.loads((target / "summary.json").read_bytes()), saved["summary"])
                with (target / "review.csv").open(encoding="utf-8-sig", newline="") as stream:
                    self.assertEqual(len(list(csv.DictReader(stream))), saved["summary"]["graph_review_pairs"])
                rebuilt = self.root / folder
                publish(source, rebuilt, saved)
                for path in rebuilt.iterdir():
                    self.assertEqual(path.read_bytes(), (target / path.name).read_bytes(), path.name)

    def test_local_comparison_rejects_mixed_run(self):
        snapshot = example_snapshot("replay")
        snapshot["summary"]["previous_uncertain"] -= 1
        with self.assertRaisesRegex(ValueError, "предыдущим прогоном"):
            write_dashboard(snapshot, self.output)
        self.assertFalse(self.output.exists())

    def test_reject_other_run_before_write(self):
        summary = json.loads(self.summary.read_text(encoding="utf-8"))
        evaluation = json.loads(self.evaluation.read_text(encoding="utf-8"))
        evaluation["counts"]["candidate_pairs"] = 296
        self.output.write_text("previous", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Число пар"):
            write_dashboard({"summary": summary, "evaluation": evaluation}, self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous")

    def test_standalone_roundtrip_escapes_script_endings(self):
        data_path = self.root / "dashboard_data.json"
        summary = json.loads(self.summary.read_text(encoding="utf-8"))
        summary["model"] = "</script><script>alert(123)</script>"
        write_dashboard({"summary": summary}, self.output, data_path)
        html = self.output.read_text(encoding="utf-8")
        self.assertNotIn(summary["model"], html)
        self.assertEqual(json.loads(data_path.read_text(encoding="utf-8"))["summary"], summary)
        main(["--data", str(data_path)])
        self.assertEqual(self.output.read_text(encoding="utf-8"), html)
