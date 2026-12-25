import json

import pytest

from scripts import run_graph_impact as impact


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    target = tmp_path_factory.mktemp("impact")
    saved = impact.DEFAULT_OUTPUT / "decisions.jsonl"
    initial = saved.read_bytes()
    impact.main(["--output", str(target)])
    assert saved.read_bytes() == initial
    data = json.loads((target / "impact.json").read_text(encoding="utf-8"))
    html = (target / "impact.html").read_text(encoding="utf-8")
    assert "Исходный прогон" in html and "Имитация ошибок" in html
    assert "Синтетический тест порядка" in html
    assert all(url in html for url in data["sources"])
    return data


def test_false_bridge_changes_whole_group_only_with_incomplete_address(result):
    tests = result["simulations"]
    bridge, blocked = tests["false_bridge"], tests["address_guard"]
    assert bridge["pair"] == blocked["pair"] == list(impact.GW)
    assert bridge["before"] == blocked["before"]
    assert bridge["new_label"] == blocked["new_label"] == "same_branch"
    assert bridge["address_override"]["both_runs"] == "улица долгоозёрная"
    assert bridge["affected_count"] == 3
    assert set(bridge["affected_ids"]) == {*impact.GW, "https://gwfitness.ru/"}
    assert bridge["after"]["component_count"] == bridge["before"]["component_count"] - 1
    assert bridge["after"]["groups"] == [bridge["affected_ids"]]
    assert blocked["affected_count"] == 0
    assert blocked["before"]["groups"] == blocked["after"]["groups"]
    assert any(r["reason"] == "address_conflict" for r in blocked["after"]["review"])


def test_removing_answer_does_not_create_a_ban(result):
    case = result["simulations"]["missing_duplicate"]
    assert case["old_label"] == "same_branch" and case["new_label"] is None
    assert case["before"]["groups"] == [sorted(impact.STAR)]
    assert case["after"]["groups"] == [[node] for node in sorted(impact.STAR)]
    assert case["affected_count"] == 2 and not case["after"]["bans"]
    assert case["after"]["component_count"] == case["before"]["component_count"] + 1


def test_explicit_ban_preserves_both_groups(result):
    case = result["simulations"]["ban_guard"]
    assert case["affected_count"] == 0
    assert case["before"]["groups"] == case["after"]["groups"]
    rejection = next(r for r in case["after"]["review"] if r["reason"] == "forbidden_pair")
    assert impact.pair_key(rejection["blocked_by"]) == frozenset(impact.NORTH)
    assert rejection["blocked_by"] in case["after"]["bans"]


def test_priority_depends_on_ids_not_input_order(result):
    order = result["synthetic_order_test"]
    assert order["original"] == order["reversed_input"] == [["A", "B"], ["C"]]
    assert order["reversed_ids"] == [["A"], ["B", "C"]]


def test_simulation_does_not_mutate_records_or_hide_redundant_paths():
    cards = [{"card_id": i} for i in range(3)]
    rows = [{"left_id": a, "right_id": b, "label": "same_branch"}
            for a, b in [(0, 1), (0, 2), (1, 2)]]
    decisions = {impact.pair_key(r): r for r in rows}
    case = impact.compare(cards, decisions, (0, 1), None)
    assert case["affected_count"] == 0
    assert len(decisions) == 3
    assert case["before"]["groups"] == case["after"]["groups"] == [(0, 1, 2)]


def test_missing_gold_pair_stops_before_writing(tmp_path):
    gold = tmp_path / "gold.csv"
    gold.write_text("left_id,right_id,expected_label,reason\n", encoding="utf-8")
    with pytest.raises(ValueError):
        impact.main(["--gold", str(gold), "--output", str(tmp_path)])
    assert not (tmp_path / "impact.json").exists()
