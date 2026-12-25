"""Контракт задачи №14. Сеть для тестов не нужна."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from scripts import run_candidates
from src.analyzer.matcher_output import evaluate_matcher
from src.graph import build_components
from src.matcher import build_pairs, classify_pairs
from src.matcher.batch import classify_file
from src.matcher.model import LABELS, ModelConfig, ModelError, check_model
from tests.test_model import CONFIG, answer, pair, read_rows, response


def reply(result):
    result_mock = Mock()
    result_mock.json.return_value = result
    return result_mock


def test_stream_preserves_ids_repeats_and_order(monkeypatch):
    cards = run_candidates.load_cards(Path("examples/cards_sample.json"))
    by_id = {c["card_id"]: c for c in cards}
    a, b = cards[-1]["card_id"], cards[-2]["card_id"]
    # Здесь проверяем передачу меток и URL. Убираем конфликт улиц и номеров
    # из тестовых данных, иначе сработает отдельное правило проверки адресов.
    for field in ("raw", "norm"):
        by_id[b][field]["address"] = by_id[a][field]["address"]
    pairs = [{"left_id": a, "right_id": b}] * 4
    assert LABELS == ("same_branch", "different_branch", "different_company", "uncertain")
    post = Mock(side_effect=[reply(response(json.dumps(answer(label)))) for label in LABELS])
    monkeypatch.setattr(requests.Session, "post", post)
    results = classify_pairs(by_id, iter(pairs), config=CONFIG)
    assert post.call_count == 0
    for n, label in enumerate(LABELS, 1):
        assert next(results) == {**pairs[0], **answer(label)}
        assert post.call_count == n
    assert list(results) == []
    request = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
    assert request["left"]["raw"]["address"] == by_id[a]["raw"]["address"]
    assert request["left"]["norm"]["address"] == by_id[a]["norm"]["address"]
    assert request["left"]["source"] == "2gis"
    assert a not in str(request) and "company_id" not in str(request)


def test_services_and_flags_from_both_formats(monkeypatch):
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    left = next(card for card in cards if card["services"] and card["flags"])
    right = run_candidates.load_cards(Path("examples/cards_sample.json"))[1]
    right["raw"]["services"] = ["Бассейн", "Сауна"]
    post = Mock(return_value=reply(response(json.dumps(answer("uncertain")))))
    monkeypatch.setattr(requests.Session, "post", post)
    ids = {"left_id": left["card_id"], "right_id": right["card_id"]}
    assert list(classify_pairs([left, right], [ids], config=CONFIG)) == [{**ids, **answer("uncertain")}]
    data = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
    assert data["left"]["services"] == left["services"]
    assert data["right"]["services"] == right["raw"]["services"]
    assert "domain_conflict" in data["right"]["flags"]
    assert data["right"]["norm"]["own_domain"] is None


@pytest.mark.parametrize("bad, fragment", [
    (requests.Timeout(), "Таймаут"),
    (requests.ConnectionError(), "недоступен"),
    (reply(response("{")), "JSON"),
    (reply(response('{"label":"other","reason":"ok"}')), "метка"),
    (reply(response('{"label":"same_branch"}')), "reason"),
    (reply(response('{"label":"same_branch","reason":1}')), "reason"),
    (reply(response('{"label":"same_branch","reason":"  "}')), "reason"),
    (reply(response(json.dumps({"label":"same_branch","reason":"я" * 301}))), "reason"),
    (reply(response(json.dumps(dict(answer("same_branch"), left_id=123)))), "JSON"),
    (reply({"choices": []}), "структура"),
])
def test_error_then_success(monkeypatch, bad, fragment):
    post = Mock(side_effect=[bad, reply(response(json.dumps(answer("same_branch"))))])
    monkeypatch.setattr(requests.Session, "post", post)
    p = pair()
    bad_row, ok_row = classify_pairs([p["left"], p["right"]], [p, p], config=CONFIG)
    assert bad_row["label"] == "uncertain" and fragment in bad_row["reason"]
    assert ok_row == {"left_id": 1, "right_id": 2, **answer("same_branch")}


def test_missing_card_and_empty_pairs():
    assert list(classify_pairs([], [], config=CONFIG)) == []
    result, = classify_pairs([], [pair()], config=CONFIG)
    assert result["label"] == "uncertain" and "отсутствует" in result["reason"]


def test_unavailable_model_keeps_file(monkeypatch, tmp_path):
    target = tmp_path / "predictions.jsonl"
    target.write_text("old", encoding="utf-8")
    monkeypatch.setattr(requests.Session, "get", Mock(side_effect=requests.ConnectionError()))
    with pytest.raises(ModelError, match="недоступен"):
        classify_file(tmp_path / "inputs.jsonl", target, CONFIG)
    assert target.read_text(encoding="utf-8") == "old"
    monkeypatch.setattr(requests.Session, "get", Mock(return_value=reply({"data": [{"id": "other"}]})))
    with pytest.raises(ModelError, match="отсутствует"):
        check_model(CONFIG)


@pytest.mark.parametrize("timeout", ["0", "-1", "inf", "nan", "invalid"])
def test_invalid_timeout(monkeypatch, timeout):
    monkeypatch.setenv("LLM_TIMEOUT", timeout)
    with pytest.raises(ModelError, match="LLM_TIMEOUT"):
        ModelConfig.from_env()


def test_first_ten_and_saved_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(run_candidates, "OUTPUT", tmp_path)
    monkeypatch.setattr("src.matcher.batch.check_model", lambda config: None)
    predict = Mock(return_value=answer("uncertain"))
    monkeypatch.setattr("src.matcher.llm.classify_pair", predict)
    run_candidates.main(["--classify", "benchmark"])
    run_candidates.main(["--classify", "benchmark"])
    assert predict.call_count == 20
    stats = json.loads((tmp_path / "benchmark.json").read_text(encoding="utf-8"))
    assert stats["pairs"] == 10 and stats["estimated_full_s"] >= 0
    candidates = read_rows(tmp_path / "candidates.jsonl")
    assert stats["total_pairs"] == len(candidates)
    assert read_rows(tmp_path / "benchmark_requests.jsonl") == candidates[:10]
    run_candidates.main(["--classify", "all"])
    assert predict.call_count == len(candidates) + 10
    predict.side_effect = AssertionError("Граф не должен вызывать модель")
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    decisions = read_rows(tmp_path / "predictions.jsonl")
    groups, review = build_components(cards, decisions)
    assert len(groups) == len(cards) and len(review) == len(candidates)


def test_analyzer_separates_service_failure_and_model_uncertainty(tmp_path):
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    sample = run_candidates.write_pairs(cards, build_pairs(cards), tmp_path)
    results = [
        {"left_id": row["left_id"], "right_id": row["right_id"], **answer(label)}
        for row, label in zip(sample, ("same_branch", "uncertain", "uncertain"))
    ]
    results[-1]["error"] = "timeout"
    groups, review = build_components(cards, results)
    report = evaluate_matcher("tests/fixtures/gold.csv", cards, sample, results, groups)
    assert report["metrics"]["classification_accuracy"]["ratio"] == 0.5
    assert report["metrics"]["uncertain_answers"]["denominator"] == 2
    assert report["unanswered"][0]["model_error"] == "timeout"
    assert report["errors"][-1]["model_reason"] == "Объяснение модели"
    assert any(row["reason"] == "model_error" for row in review)


def test_csv_to_url_cards_and_graph(tmp_path, monkeypatch):
    import csv

    from scripts import run_graph
    from src.matcher.cards import prepare_cards

    with run_candidates.CSV_PATH.open(encoding="utf-8-sig", newline="") as file:
        cards, _ = prepare_cards(csv.DictReader(file))
    path = tmp_path / "prepared.json"
    path.write_text(json.dumps(cards), encoding="utf-8")
    monkeypatch.setattr(run_candidates, "OUTPUT", tmp_path)
    monkeypatch.setattr("src.matcher.batch.check_model", lambda config: None)
    monkeypatch.setattr("src.matcher.llm.classify_pair", Mock(return_value=answer("uncertain")))
    run_candidates.main(["--cards", str(path), "--classify", "all"])
    decisions = tmp_path / "predictions.jsonl"
    assert len(read_rows(decisions)) == len(build_pairs(cards)) > 0
    assert all(row["left_id"].startswith("http") for row in read_rows(decisions))
    monkeypatch.setattr(requests.Session, "get", Mock(side_effect=AssertionError))
    run_graph.main(["--cards", str(path), "--predictions", str(decisions), "--output", str(tmp_path)])
    groups = json.loads((tmp_path / "components.json").read_text(encoding="utf-8"))
    assert {g["component_id"] for g in groups} == {card["card_id"] for card in cards}


def test_four_examples_are_valid_candidates():
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    pairs = {(p["left_id"], p["right_id"]) for p in build_pairs(cards)}
    rows = read_rows(Path("examples/decisions_fixture.jsonl"))
    assert {r["label"] for r in rows} == set(LABELS)
    assert all((r["left_id"], r["right_id"]) in pairs and r["reason"] for r in rows)
    groups, review = build_components(cards, rows)
    assert {"component_id": 24, "card_ids": [24, 128]} in groups
    assert review == [{"left_id": 1, "right_id": 32, "reason": "uncertain"}]


def test_incomplete_and_duplicate_json_keys(monkeypatch):
    post = Mock(side_effect=[
        reply(response('{"label":"same_branch","label":"different_branch","reason":"A"}')),
        reply(response(json.dumps({"label": "uncertain", "reason": chr(0xd800)}))),
        reply(response(json.dumps(answer("same_branch")), finish="length")),
    ])
    monkeypatch.setattr(requests.Session, "post", post)
    p = pair()
    rows = list(classify_pairs([p["left"], p["right"]], [p] * 3, config=CONFIG))
    assert len(rows) == 3
    assert all(r["label"] == "uncertain" and "Техническая ошибка" in r["reason"] for r in rows)


def test_configured_model_present_and_uses_no_proxy(monkeypatch):
    def get(session, url, **kwargs):
        assert session.trust_env is False
        assert kwargs["allow_redirects"] is False
        assert url == CONFIG.base_url + "/models"
        return reply({"data": [{"id": CONFIG.model}]})

    monkeypatch.setattr(requests.Session, "get", get)
    check_model(CONFIG)


@pytest.mark.parametrize("label", LABELS)
def test_shared_network_page_keeps_original_response(tmp_path, monkeypatch, label):
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    p = next(p for p in build_pairs(cards) if p["left_id"] == 1 and p["right_id"] == 31)
    expected = "different_company" if label == "different_company" else "uncertain"
    predict = Mock(return_value=answer(label))
    monkeypatch.setattr("src.matcher.llm.classify_pair", predict)
    monkeypatch.setattr("src.matcher.batch.check_model", lambda config: None)
    decision, = classify_pairs(cards, [p], config=CONFIG)
    assert decision["label"] == expected
    run_candidates.write_pairs(cards, [p], tmp_path)
    target = tmp_path / "results.jsonl"
    for _ in range(2):
        classify_file(tmp_path / "candidates.jsonl", target, CONFIG)
        row, = read_rows(target)
        assert all(row[key] == value for key, value in decision.items())
        if expected != label:
            assert row["model_answer"] == answer(label)
    assert predict.call_count == 2


@pytest.mark.parametrize("label", LABELS)
def test_no_address_cannot_establish_branch(monkeypatch, label):
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    pairs = [{"left_id": 10, "right_id": 77}, {"left_id": 93, "right_id": 15}]
    monkeypatch.setattr("src.matcher.llm.classify_pair", Mock(return_value=answer(label)))
    results = list(classify_pairs(cards, pairs, config=CONFIG))
    assert len(results) == len(pairs)
    expected = "different_company" if label == "different_company" else "uncertain"
    assert all(row["label"] == expected for row in results)
    if expected != label:
        assert all("нет адреса" in row["reason"] for row in results)


def test_contradictory_same_branch_cannot_merge_two_addresses(monkeypatch):
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    pairs = [
        {"left_id": 144, "right_id": 145},  # Разные улицы и номера домов.
        {"left_id": 19, "right_id": 118},  # Федора и Фёдора, дом 8.
    ]
    monkeypatch.setattr("src.matcher.llm.classify_pair", Mock(return_value=answer("same_branch")))
    results = list(classify_pairs(cards, pairs, config=CONFIG))
    assert [r["label"] for r in results] == ["uncertain", "same_branch"]
    groups, review = build_components(cards, results)
    assert review == [{"left_id": 144, "right_id": 145, "reason": "uncertain"}]
    assert [g["card_ids"] for g in groups if len(g["card_ids"]) > 1] == [[19, 118]]
