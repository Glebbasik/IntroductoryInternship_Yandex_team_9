"""Проверка воспроизводимости сохранённых наблюдений и пустых пакетов."""

from collections import Counter
from pathlib import Path

import pytest

from scripts import gold_review
from scripts.run_review_snapshot import BASE, check_city, reproduce
from src.dataset.snapshots import read_json
from src.dataset.spb_fitness import osm_cards


def test_reproduce_spb_snapshot(tmp_path):
    output = tmp_path / "snapshot"
    reproduce(output)
    state = read_json(output / "spb/manifest.json")
    assert state["status"] == "inputs_verified"
    assert state["missing_artifacts"] == ["decisions.jsonl"]
    assert state["candidate_pairs"] == 7050
    data = output / "big_data"
    old = read_json(data / "old_cards.json")
    new = read_json(data / "new_cards.json")
    assert len(old) == 1007 and len(new) == 361
    assert {c["card_id"] for c in old} == {c["card_id"] for c in read_json(output / "spb/input_cards.json")}
    assert read_json(data / "cards_1007.json") == old
    assert read_json(data / "cards.json") == old + new
    assert all(c["norm"]["city"] == "санкт-петербург" for c in old + new)
    assert read_json(data / "manifest.json") == read_json(BASE / "spb_expansion/manifest.json")
    result = read_json(output / "observed/summary.json")
    assert result == read_json(BASE / "observed/summary.json")
    assert result["days_moscow"] == {"15": 25}
    assert result["confirmed_in_window"] == 0
    rows = gold_review.read_csv(output / "observed/changes.csv")
    assert rows == gold_review.read_csv(BASE / "observed/changes.csv")
    assert Counter(row["card_id"] for row in rows).most_common()[0][1] == 6
    assert len(rows) == 150
    with pytest.raises(FileExistsError):
        reproduce(output)


def test_wrong_city_is_rejected():
    with pytest.raises(ValueError, match="Санкт-Петербург"):
        check_city([{"card_id": "id", "norm": {"city": "Казань"}}])
    data = read_json(BASE / "spb_osm.json")
    data["elements"][0]["tags"]["addr:city"] = "Москва"
    with pytest.raises(ValueError, match="Санкт-Петербург"):
        osm_cards(data)


def test_packets_match_fixed_sample_and_do_not_disclose_labels():
    folder = Path("examples/gold_review")
    plan = read_json(folder / "assignments.json")
    proposed = gold_review.read_csv("tests/fixtures/gold_extended.csv")
    primary, secondary = {}, {}
    for packet in plan["packets"]:
        records = gold_review.read_csv(folder / "packets" / packet["file"])
        assert [r["pair_id"] for r in records] == packet["pair_ids"]
        mapping = primary if packet["role"] == "primary" else secondary
        for row in records:
            assert not any(row[key] for key in ("label", "reason", "confirmation_source"))
            assert "expected_label" not in row and "candidate_selected" not in row
            assert row["pair_id"] not in mapping
            mapping[row["pair_id"]] = row["annotator"]
    assert len(primary) == 100 and len(secondary) == 25
    assert set(primary) == {row["pair_id"] for row in proposed}
    assert set(secondary) == {row["pair_id"] for row in proposed if row["peer_review_required"] == "true"}
    assert all(primary[key] != reviewer for key, reviewer in secondary.items())
