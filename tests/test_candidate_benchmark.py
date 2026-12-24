import csv
import json
from collections import Counter
from math import comb

import pytest

from scripts import run_candidate_benchmark as benchmark
from src.analyzer import load_gold
from src.analyzer.candidate_benchmark import (
    compare_selection, exhaustive, group_impact, nested_samples, quality,
)
from src.matcher.candidates import RULES, build_pairs


def card(i, name="Фитнес Альфа", domain="alpha.test", address="улица мира, 1"):
    return {"card_id": f"https://2gis.ru/firm/{i}",
            "norm": {"name": name, "own_domain": domain, "city": "спб", "address": address}}


def test_overlapping_keys_count_repeated_visits_but_emit_one_pair():
    cards = [card(2), card(1), card(3, None, "2gis.ru", None)]
    row, pairs = compare_selection(cards, 1)
    assert row["full_checks"] == 3
    assert row["group_visits"] == 4  # домен, два ключа названия и адрес
    assert row["repeat_visits"] == 3
    assert len(pairs) == row["unique_candidates"] == 1
    assert pairs[0]["reasons"] == list(RULES)
    assert pairs == exhaustive(reversed(cards))
    assert all(row[k] > 0 for k in ("full_peak_bytes", "indexed_peak_bytes"))


def test_nested_samples_are_stable_and_copies_do_not_change_real_ids():
    cards = [card(i) for i in range(5)]
    samples = list(nested_samples(cards, [4, 2, 4, 6], 9, copies=3))
    assert samples == list(nested_samples(reversed(cards), [2, 4], 9, copies=3))
    assert [len(s) for _, s in samples] == [2, 4, 5, 15]
    for (_, small), (_, large) in zip(samples, samples[1:]):
        assert large[:len(small)] == small
    assert samples[-1][0] == "stress"
    assert len({c["card_id"] for c in samples[-1][1]}) == 15
    with pytest.raises(ValueError, match="уникальными"):
        list(nested_samples([card(1), card(1)], [], 9))


def test_group_impact_counts_only_incremental_contribution():
    cards = [card(1), card(2), card(3, "фитнес бета", None, None)]
    changes = {r["key"]: r["delta_candidates"] for r in group_impact(cards, build_pairs(cards))}
    assert changes["2gis.ru"] == changes["спб / фитнес"] == 2
    assert changes["alpha.test"] == 0
    cards = [card(1, None, address=None), card(2, None, address=None)]
    assert group_impact(cards, build_pairs(cards))[0]["delta_candidates"] == -1


def test_precision_excludes_ambiguous_and_unknown_but_counts_false_positives():
    cards = [card(i) for i in range(5)]
    pairs = build_pairs(cards)
    gold = [dict(p, expected_label=label) for p, label in zip(
        pairs, ["duplicate", "different_branch", "uncertain", "duplicate"]
    )]
    answers = [dict(p, label="same_branch") for p in pairs]
    metrics = quality(gold, cards, pairs[:3] + pairs[4:], answers)
    assert (metrics["recall_num"], metrics["recall_den"]) == (1, 2)
    assert (metrics["precision_num"], metrics["precision_den"]) == (1, 2)
    assert quality([], cards, pairs)["precision_num"] is None


def test_spb_snapshot_matches_archived_run():
    cards = benchmark.read_cards(benchmark.SNAPSHOT)
    summary = json.loads(benchmark.SPB_REPORT.with_name("summary.json").read_bytes())
    assert len(cards) == len({c["card_id"] for c in cards}) == summary["cards"]
    assert Counter(c["source"] for c in cards) == summary["sources"]
    pairs = build_pairs(cards)
    assert len(pairs) == summary["candidate_pairs"]
    assert exhaustive(cards) == pairs
    gold = load_gold(benchmark.DEFAULT_GOLD)
    metrics = quality(gold, cards, pairs)
    report = json.loads(benchmark.SPB_REPORT.read_bytes())
    result = benchmark.spb_precision(report, gold, pairs, metrics)
    assert (result["gold_pairs"], result["recall_num"], result["recall_den"]) == (11, 5, 5)
    assert (result["precision_num"], result["precision_den"]) == (3, 3)
    report["errors"] = []
    with pytest.raises(ValueError, match="не согласуется"):
        benchmark.spb_precision(report, gold, pairs, metrics)


def test_cli_separates_real_stress_and_replay(tmp_path):
    source = tmp_path / "custom.json"
    source.write_text(json.dumps([card(i) for i in range(3)]))
    benchmark.main(["--cards", str(source), "--sizes", "2", "--copies", "2",
                    "--repeats", "1", "--output", str(tmp_path)])

    def rows(name):
        with (tmp_path / name).open(encoding="utf-8") as file:
            return list(csv.DictReader(file))

    selection = rows("selection.csv")
    assert [r["sample"] for r in selection] == ["real", "real", "stress", "replay"]
    assert int(selection[2]["full_checks"]) == comb(6, 2)
    assert all(r["cards"] != "6" for r in rows("quality.csv"))
    assert (tmp_path / "selection.png").stat().st_size > 0
    _, addition, full = rows("incremental.csv")
    assert int(addition["new_decisions"]) + int(addition["reused_decisions"]) == int(full["pairs"])
    assert addition["components"] == full["components"]
