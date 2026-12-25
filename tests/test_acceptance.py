"""Контрольные прогоны из версии, переданной на ревью. Внешние сервисы не нужны."""

import csv
import json
from collections import Counter
from pathlib import Path

import pytest

from scripts import run_dataset, run_incremental, run_matching
from src.dashboard.builder import write_dashboard

DECISIONS = Path("data/processed/decisions.jsonl")
CSV = Path("data/extracted_websites.csv")
FIXTURE = Path("examples/decisions_fixture.jsonl")
METRICS = ("duplicate_candidate_recall", "classification_accuracy", "uncertain_answers",
           "false_merges", "missed_duplicates")


def replay(root, decisions=DECISIONS, gold=run_matching.DEFAULT_GOLD):
    assert run_matching.run_pipeline(
        CSV, root, root / "report.md", decisions_path=decisions, gold_path=gold,
    ) == 0
    return json.loads((root / "dashboard_data.json").read_bytes())


@pytest.fixture(scope="module")
def complete(tmp_path_factory):
    return replay(tmp_path_factory.mktemp("complete"))


def fractions(report):
    return [(report["metrics"][key]["numerator"], report["metrics"][key]["denominator"])
            for key in METRICS]


def test_full_replay_partition_and_metrics(complete):
    summary, details = complete["summary"], complete["details"]
    assert (summary["cards"], summary["candidate_pairs"], summary["components"]) == (146, 296, 134)
    assert summary["status"] == "complete" and details["unverified"] == []
    members = [uid for group in details["components"] for uid in group["card_ids"]]
    assert len(set(members)) == len(members) == 146
    assert set(members) == {c["id"] for c in details["cards"]}
    assert len(details["graph_links"]["same_branch"]) == 12
    assert Counter(r["reason"] for r in details["review"] if r["origin"] == "graph") == {
        "address_conflict": 2, "uncertain": 144}
    report = complete["evaluation"]
    assert fractions(report) == [(5, 5), (10, 12), (3, 15), (0, 7), (0, 5)]
    assert fractions(report["without_prompt_controls"]) == [(4, 4), (7, 9), (3, 12), (0, 5), (0, 4)]


def test_partial_replay_and_protection(tmp_path):
    data = replay(tmp_path, FIXTURE)
    assert data["summary"]["status"] == "partial"
    assert len(data["details"]["unverified"]) == 292
    assert len(data["details"]["decisions"]) == 4
    assert "| Непроверенные пары | 292 |" in (tmp_path / "report.md").read_text(encoding="utf-8")
    target = tmp_path / "decisions.jsonl"
    target.write_bytes(DECISIONS.read_bytes())
    with pytest.raises(ValueError, match="отдельный --output"):
        replay(tmp_path, FIXTURE)
    assert target.read_bytes() == DECISIONS.read_bytes()


def test_preliminary_labels_are_not_independent(tmp_path):
    path = Path("tests/fixtures/gold_extended.csv")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len({r["pair_id"] for r in rows}) == len(rows) == 100
    summary = json.loads(Path("examples/gold_preliminary_summary.json").read_bytes())
    assert summary["human_peer_reviews_completed"] == 0 and summary["human_peer_reviews_required"] == 25
    assert sum(r["peer_review_required"] == "true" for r in rows) == 25
    assert all(r["human_review_status"] == "pending" for r in rows)
    report = replay(tmp_path, gold=path)["evaluation"]
    assert report["counts"]["gold_candidates"] == 61
    assert fractions(report) == [(10, 10), (21, 31), (29, 61), (0, 60), (1, 10)]
    assert fractions(report["without_prompt_controls"]) == [(9, 9), (18, 28), (29, 58), (0, 58), (1, 9)]
    assert report["without_prompt_controls"]["excluded_gold_pairs"] == 3
    for name in ("report.html", "report.md"):
        assert "Предварительная разметка" in (tmp_path / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("field", ["cards", "pairs", "components", "decisions", "graph_links"])
def test_damage_with_unchanged_counts_is_rejected(complete, field, tmp_path):
    data = json.loads(json.dumps(complete))
    details = data["details"]
    if field == "graph_links":
        details[field]["same_branch"][0] = details[field]["different_company"][0]
    else:
        details[field][0] = details[field][1]
    output = tmp_path / "report.html"
    output.write_bytes(b"old")
    with pytest.raises(ValueError):
        write_dashboard(data, output)
    assert output.read_bytes() == b"old"


def test_incremental_matches_independent_full_run(tmp_path):
    result = run_incremental.run_experiment(CSV, DECISIONS, tmp_path, 116, 9, run_matching.DEFAULT_GOLD)
    assert result["identical"] and not result["differences"]
    stats = result["incremental"]
    assert (stats["reused_decisions"], stats["new_old"], stats["new_new"]) == (186, 100, 10)
    assert (stats["accepted"], stats["forbidden"], stats["review_pairs"]) == (12, 138, 175)
    assert json.loads((tmp_path / "incremental.json").read_bytes()) == json.loads(
        (tmp_path / "full.json").read_bytes())


def test_same_seed_reproduces_archived_subsets(tmp_path):
    for name in ("first", "second"):
        assert run_dataset.main(["prepare", "--input", str(CSV), "--sizes", "50", "100", "146",
                                 "500", "1007", "3000", "--seed", "42", "--old-size", "116",
                                 "--output", str(tmp_path / name)]) == 0
    for path in (tmp_path / "first").glob("*cards*.json"):
        assert path.read_bytes() == (tmp_path / "second" / path.name).read_bytes()
        assert json.loads(path.read_bytes()) == json.loads(
            (Path("examples/dataset/csv_demo") / path.name).read_bytes())


def test_actual_recheck_status(tmp_path):
    folder = Path("examples/dataset")
    plan = folder / "recheck_demo"
    target = tmp_path / "result"
    assert run_dataset.main(["compare-recheck", "--baseline", str(plan / "baseline.csv"),
                             "--observations", str(plan / "observations_template.csv"),
                             "--as-of", "2026-12-24", "--output", str(target)]) == 0
    report = json.loads((target / "summary.json").read_bytes())
    assert report == json.loads((folder / "recheck_status/summary.json").read_bytes())
    assert report["confirmed_in_window"] == 0 and report["statuses"] == {"not_checked": 25}
