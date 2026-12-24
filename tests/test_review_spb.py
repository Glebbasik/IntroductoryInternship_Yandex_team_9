"""Проверка воспроизводимости петербургской выборки №24."""

import json
from pathlib import Path

import pytest

from scripts import gold_review
from scripts.run_matching import run_pipeline


def test_spb_review_replay(tmp_path):
    base = Path("examples/review_spb")
    run = tmp_path / "run"
    packets = tmp_path / "packets"
    gold = base / "assessments.csv"
    run_pipeline(
        Path("data/extracted_websites.csv"), run, tmp_path / "report.md",
        decisions_path=Path("data/processed/decisions.jsonl"), gold_path=gold,
    )
    assert json.loads((run / "evaluation.json").read_text()) == json.loads(
        (base / "evaluation.json").read_text()
    )
    manifest = gold_review.build_packets(
        "data/extracted_websites.csv", run / "cards.jsonl", run / "pairs.jsonl",
        "tests/fixtures/gold.csv", packets, 100, ["A", "B"],
        replacements=base / "exclusions.csv",
    )
    reviewed = gold_review.read_csv(gold)
    assert len(reviewed) == 100
    assert {r["pair_id"] for r in reviewed} == {r["pair_id"] for r in manifest["pairs"]}
    peer = {r["pair_id"] for r in manifest["pairs"] if r["secondary_annotator"]}
    assert len(peer) == 25
    assert peer == {r["pair_id"] for r in reviewed[:25]}
    assert gold_review.progress(packets)["independent_pairs"] == 0
    assert sum(r["sampling_group"] == "replacement" for r in manifest["pairs"]) == 4
    with (packets / "snapshot/replacements.csv").open("a") as f:
        f.write("changed")
    with pytest.raises(ValueError, match="Изменился исходный снимок"):
        gold_review.load_manifest(packets)
