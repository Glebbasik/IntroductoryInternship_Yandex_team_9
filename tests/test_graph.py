import json
from itertools import permutations

import pytest

from scripts import run_graph
from scripts.run_candidates import CSV_PATH, load_cards
from src.graph import build_components, build_graph


def cards(*ids):
    return [{"card_id": node, "flags": []} for node in ids]


def decision(left, right, label="same_branch"):
    return {"left_id": left, "right_id": right, "label": label}


def test_empty_graph_and_singleton():
    assert build_components([], []) == ([], [])
    assert build_components(cards(7), []) == ([{"component_id": 7, "card_ids": [7]}], [])


def test_direct_links_are_unique_and_separate_from_network_and_bans():
    links = [
        decision(3, 1, "duplicate"), decision(2, 1), decision(2, 3), decision(3, 2),
        decision(4, 3, "different_branch"), decision(3, 4, "different_branch"),
        decision(5, 1, "different_company"), decision(2, 4), decision(5, 4, "uncertain"),
        {**decision(5, 2, "different_branch"), "error": "timeout"},
    ]
    result = build_graph(cards(1, 2, 3, 4, 5), iter(links))
    assert build_graph(cards(5, 2, 1, 4, 3), reversed(links)) == result
    assert [g["card_ids"] for g in result.components] == [[1, 2, 3], [4], [5]]
    assert result.links == {
        "same_branch": [decision(1, 2), decision(1, 3), decision(2, 3)],
        "different_branch": [decision(3, 4, "different_branch")],
        "different_company": [decision(1, 5, "different_company")],
    }
    assert result.review[0]["blocked_by"] == decision(3, 4, "different_branch")


def test_bfs_long_chain_and_isolated_vertex():
    count = 2500
    result = build_graph(cards(*range(count + 1)), (decision(i, i + 1) for i in range(count - 1)))
    assert result.components == [
        {"component_id": 0, "card_ids": list(range(count))},
        {"component_id": count, "card_ids": [count]},
    ]
    assert len(result.links["same_branch"]) == count - 1


def test_chain_keeps_isolate_and_uses_smallest_id():
    links = [decision(8, 3), decision(8, 5)]
    components, review = build_components(cards(9, 8, 5, 3), links)
    assert components == [
        {"component_id": 3, "card_ids": [3, 5, 8]},
        {"component_id": 9, "card_ids": [9]},
    ]
    assert review == []


def test_order_of_cards_decisions_and_conflicts_is_stable():
    links = [
        decision(3, 4), decision(4, 1), decision(2, 3), decision(2, 1, "different_company"),
        decision(1, 3, "different_branch"), decision(4, 5, "uncertain"),
    ]
    inputs = cards(1, 2, 3, 4, 5)
    expected = build_components(inputs, links)
    assert expected[1][0]["blocked_by"] == decision(1, 2, "different_company")
    assert build_components(reversed(inputs), reversed(links)) == expected


def test_cycle_and_repeated_links_do_not_duplicate_cards():
    links = [decision(3, 1), decision(2, 3), decision(1, 2), decision(3, 2)]
    assert build_components(cards(3, 1, 2), links) == (
        [{"component_id": 1, "card_ids": [1, 2, 3]}], []
    )


@pytest.mark.parametrize("ban", ["different_branch", "different_company"])
def test_ban_wins_over_indirect_link_in_every_order(ban):
    decisions = [decision("B", "A"), decision("C", "B"), decision("C", "A", ban)]
    expected = [
        {"component_id": "A", "card_ids": ["A", "B"]},
        {"component_id": "C", "card_ids": ["C"]},
    ]
    rejected = [{
        "left_id": "B", "right_id": "C", "reason": "forbidden_pair",
        "blocked_by": decision("A", "C", ban),
    }]
    for order in permutations(decisions):
        assert build_components(cards("C", "A", "B"), iter(order)) == (expected, rejected)


def test_conflict_between_non_endpoint_members_of_two_groups():
    decisions = [
        decision(3, 4), decision(4, 1), decision(2, 3),
        decision(1, 2, "different_company"),
    ]
    groups, review = build_components(cards(1, 2, 3, 4), decisions)
    assert [g["card_ids"] for g in groups] == [[1, 4], [2, 3]]
    assert review == [{
        "left_id": 3, "right_id": 4, "reason": "forbidden_pair",
        "blocked_by": decision(1, 2, "different_company"),
    }]


def test_direct_contradiction_deduplicates_reversed_proposals():
    links = [decision(2, 1, "same_location"), decision(1, 2), decision(2, 1, "different_branch")]
    groups, review = build_components(cards(2, 1), links)
    assert len(groups) == 2
    assert len(review) == 1
    assert review[0]["blocked_by"] == decision(1, 2, "different_branch")


def test_a_fitness_network_page_cannot_bridge_two_real_clubs():
    by_id = {card["card_id"]: card for card in load_cards(CSV_PATH)}
    network, marata, kondratyevsky = [by_id[i] for i in (1, 31, 32)]
    assert "multiple_addresses" in network["flags"]
    assert "марата" in marata["norm"]["address"]
    assert "кондратьевский" in kondratyevsky["norm"]["address"]
    # Имитируем две ошибки модели без прямого запрета между клубами.
    groups, review = build_components(
        [network, marata, kondratyevsky], [decision(32, 1), decision(1, 31, "same_location")]
    )
    assert [g["card_ids"] for g in groups] == [[1], [31], [32]]
    assert review == [
        {"left_id": 1, "right_id": 31, "reason": "multiple_addresses"},
        {"left_id": 1, "right_id": 32, "reason": "multiple_addresses"},
    ]


def test_task_10_labels_and_model_errors():
    links = [
        decision(4, 1, "uncertain"), decision(1, 4, "unclear"), decision(1, 2, "same_location"),
        {**decision(2, 3, None), "error": "timeout"}, decision(3, 4, "unclear"),
    ]
    groups, review = build_components(cards(4, 3, 2, 1), links)
    assert [g["card_ids"] for g in groups] == [[1, 2], [3], [4]]
    assert review == [
        {"left_id": 1, "right_id": 4, "reason": "uncertain"},
        {"left_id": 2, "right_id": 3, "reason": "model_error"},
        {"left_id": 3, "right_id": 4, "reason": "uncertain"},
    ]


@pytest.mark.parametrize("inputs, links", [
    (cards(1, 1), []),
    (cards(1), [decision(1, 2)]),
    (cards(1), [decision(1, 1)]),
    (cards(1, 2), [decision(1, 2, "unknown")]),
])
def test_bad_input_rejected(inputs, links):
    with pytest.raises(ValueError):
        build_components(inputs, links)


def test_graph_script_includes_cards_without_candidates(tmp_path, monkeypatch):
    source = tmp_path / "predictions.jsonl"
    source.write_text(json.dumps(decision(24, 128, "same_location")) + "\n", encoding="utf-8")
    monkeypatch.setattr(run_graph, "PREDICTIONS", source)
    monkeypatch.setattr(run_graph, "OUTPUT", tmp_path)
    run_graph.main()
    components = json.loads((tmp_path / "components.json").read_text(encoding="utf-8"))
    assert {"component_id": 24, "card_ids": [24, 128]} in components
    all_ids = [node for group in components for node in group["card_ids"]]
    assert sorted(all_ids) == sorted(card["card_id"] for card in load_cards(CSV_PATH))
    assert json.loads((tmp_path / "review.json").read_text(encoding="utf-8")) == []
    links = json.loads((tmp_path / "graph_links.json").read_text(encoding="utf-8"))
    assert links["same_branch"] == [decision(24, 128)]


@pytest.mark.parametrize("address", [
    "улица некрасова, 5", "улица марата, 6", "улица марата, 5 корпус 2",
])
def test_graph_blocks_address_conflicts_even_via_partial_address(address):
    inputs = cards(1, 2, 3)
    for card, value in zip(inputs, ["улица марата, 5 корпус 1", "улица марата, 5", address]):
        card["norm"] = {"address": value}
    groups, review = build_components(inputs, [decision(1, 2), decision(2, 3)])
    assert [g["card_ids"] for g in groups] == [[1, 2], [3]]
    assert review == [{"left_id": 2, "right_id": 3, "reason": "address_conflict"}]


def test_error_does_not_merge_cards_or_create_a_ban():
    links = [
        {**decision(1, 2), "error": "timeout"},
        {**decision(2, 3, "different_company"), "error": "timeout"},
        decision(2, 3),
    ]
    groups, review = build_components(cards(1, 2, 3), links)
    assert [g["card_ids"] for g in groups] == [[1], [2, 3]]
    assert [row["reason"] for row in review] == ["model_error", "model_error"]
