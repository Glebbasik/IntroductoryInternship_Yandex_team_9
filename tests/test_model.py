import csv
import json
from unittest.mock import Mock

import pytest
import requests

from scripts import run_candidates
from src.matcher import batch, llm
from src.matcher.model import LABELS, ModelConfig, ModelError, classify_pair, request_body
from src.normalizer import normalize_card

CONFIG = ModelConfig("http://127.0.0.1:11434/v1", "test-model")


def answer(label):
    return {"label": label, "reason": "Объяснение модели"}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(batch, "check_model", lambda config: None)


def pair(left_id=1, right_id=2):
    def card(card_id, name, address):
        normalized = normalize_card({
            "name": name, "address": address, "city": "СПб", "own_domain": "fallback.test",
        })
        return {"card_id": card_id, **normalized}

    return {
        "left_id": left_id, "right_id": right_id, "reasons": ["same_domain"],
        "left": card(left_id, "Луна, салон красоты", "ул. Марата, 15"),
        "right": card(right_id, "Луна, автомойка", "ул. Марата, 16"),
    }


def response(content, finish="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


def mock_post(monkeypatch, payload):
    reply = Mock()
    reply.json.return_value = payload
    post = Mock(return_value=reply)
    monkeypatch.setattr(requests.Session, "post", post)
    return post


@pytest.mark.parametrize("label", LABELS)
def test_ollama_contract(monkeypatch, label):
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:9000/v1/")
    monkeypatch.setenv("LLM_MODEL", "qwen-test")
    monkeypatch.setenv("LLM_TIMEOUT", "87")
    post = mock_post(monkeypatch, response(json.dumps(answer(label))))
    assert classify_pair(pair()) == answer(label)
    post.assert_called_once()
    assert post.call_args.args == ("http://localhost:9000/v1/chat/completions",)
    params = post.call_args.kwargs
    assert params["timeout"] == (5, 87)
    assert params["allow_redirects"] is False
    body = params["json"]
    assert body["model"] == "qwen-test"
    assert body["reasoning_effort"] == "none"
    assert body["temperature"] == 0
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["label"]["enum"] == list(LABELS)
    content = body["messages"][1]["content"]
    assert "автомойка" in content and "салон красоты" in content
    assert "fallback.test" in content and "same_domain" not in content


def test_prompt_preserves_variants_and_does_not_assert_a_match():
    request = pair()
    for side in ("left", "right"):
        request[side] = normalize_card({"name": "Луна", "address": "ул. Седова, 1 | ул. Седова, 2"})
    system, user = request_body(request, "model")["messages"]
    assert "multiple_addresses" in system["content"]
    data = json.loads(user["content"])
    for card in data.values():
        assert "multiple_addresses" in card["flags"]
        assert card["norm"]["address"] == "улица седова, 1 | улица седова, 2"


def test_new_catalog_changes_only_source_metadata():
    request = pair()
    request["left"]["source"] = "2gis"
    original = request_body(request, "model")
    request["left"]["source"] = "new_catalog"
    updated = request_body(request, "model")

    system, user = updated["messages"]
    assert system == original["messages"][0]
    for name in ("2гис", "2gis", "new_catalog"):
        assert name not in system["content"].casefold()
    expected = json.loads(original["messages"][1]["content"])
    expected["left"]["source"] = "new_catalog"
    assert json.loads(user["content"]) == expected


@pytest.mark.parametrize(("domain", "flags"), [
    ("fallback.test", ["domain_conflict"]),
    ("fallback.test", ["conflicting_domains"]),
    ("first.test | second.test", []),
    (None, []),
])
def test_rejected_domains_cannot_leak_through_raw(domain, flags):
    request = pair()
    card = request["left"]
    card["source"] = "new_catalog"
    card["norm"]["own_domain"] = domain
    card["flags"] = flags
    data = json.loads(request_body(request, "model")["messages"][1]["content"])
    for key in ("raw", "norm"):
        assert data["left"][key]["own_domain"] is None
        assert data["right"][key]["own_domain"] == "fallback.test"
    assert card["raw"]["own_domain"] == "fallback.test"
    assert card["norm"]["own_domain"] == domain


def test_only_valid_domain_survives_mixed_raw_urls():
    request = pair()
    request["left"] = normalize_card({"own_domain": "https://2gis.ru/firm/1 | site.test"})
    left = json.loads(request_body(request, "model")["messages"][1]["content"])["left"]
    assert left["raw"]["own_domain"] is None
    assert left["norm"]["own_domain"] == "site.test"


@pytest.mark.parametrize("payload", [
    {}, {"choices": []}, response(None), response(""), response("not json"),
    response(json.dumps(answer("same_branch")), finish="length"),
    response(json.dumps(answer("unknown"))), response(json.dumps(dict(answer("uncertain"), extra=1))),
    response('["same_location"]'),
])
def test_bad_response_is_not_a_label(monkeypatch, payload):
    mock_post(monkeypatch, payload)
    with pytest.raises(ModelError):
        classify_pair(pair(), config=CONFIG)


@pytest.mark.parametrize("exception", [requests.Timeout(), requests.ConnectionError(), requests.HTTPError()])
def test_api_error(monkeypatch, exception):
    post = mock_post(monkeypatch, {})
    if isinstance(exception, requests.HTTPError):
        post.return_value.raise_for_status.side_effect = exception
    else:
        post.side_effect = exception
    with pytest.raises(ModelError):
        classify_pair(pair(), config=CONFIG)


def write_requests(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_retry_only_failed_pairs_and_refresh_changed_input(tmp_path, monkeypatch):
    source, target = tmp_path / "pairs.jsonl", tmp_path / "results.jsonl"
    rows = [pair(1, 2), pair(2, 3), pair(3, 4)]
    write_requests(source, rows)
    predict = Mock(side_effect=[answer("uncertain"), ModelError("timeout"), answer("different_branch"), answer("same_branch")])
    monkeypatch.setattr(llm, "classify_pair", predict)
    batch.classify_file(source, target, CONFIG)
    first, failed, last = read_rows(target)
    assert first["label"] == "uncertain" and "error" not in first
    assert failed["label"] == "uncertain" and failed["error"] == "timeout"
    assert last["label"] == "different_branch"

    batch.classify_file(source, target, CONFIG)
    repeated = read_rows(target)
    assert repeated[0] == first and repeated[2] == last
    assert repeated[1]["label"] == "same_branch"
    assert all(row["elapsed_s"] >= 0 for row in repeated)
    assert predict.call_count == 4 and predict.call_args.args == (rows[1],)

    predict.side_effect = None
    predict.return_value = answer("different_company")
    batch.classify_file(source, target, CONFIG)
    assert read_rows(target) == repeated and predict.call_count == 4
    rows[0]["left"]["norm"]["name"] = "новая организация"
    write_requests(source, rows)
    batch.classify_file(source, target, CONFIG)
    assert predict.call_count == 5
    assert read_rows(target)[0]["label"] == "different_company"
    batch.classify_file(source, target, ModelConfig(CONFIG.base_url, "another-model"))
    assert predict.call_count == 8


def test_continue_after_three_failed_requests(tmp_path, monkeypatch):
    source, target = tmp_path / "pairs.jsonl", tmp_path / "results.jsonl"
    write_requests(source, [pair(i, i + 1) for i in range(5)])
    predict = Mock(side_effect=ModelError("offline"))
    monkeypatch.setattr(llm, "classify_pair", predict)
    batch.classify_file(source, target, CONFIG)
    assert predict.call_count == len(read_rows(target)) == 5
    assert all(r["label"] == "uncertain" and "offline" in r["reason"] for r in read_rows(target))


def test_corrupt_cache_only_repeats_affected_request(tmp_path, monkeypatch):
    source, target = tmp_path / "pairs.jsonl", tmp_path / "results.jsonl"
    write_requests(source, [pair(1, 2), pair(2, 3)])
    predict = Mock(return_value=answer("different_company"))
    monkeypatch.setattr(llm, "classify_pair", predict)
    batch.classify_file(source, target, CONFIG)
    first, second = read_rows(target)
    cached = tmp_path / "cache" / (first["request_id"] + ".json")
    cached.write_text("{", encoding="utf-8")
    batch.classify_file(source, target, CONFIG)
    assert predict.call_count == 3 and predict.call_args.args == (pair(1, 2),)
    assert read_rows(target) == [json.loads(cached.read_text(encoding="utf-8")), second]


def test_review_keeps_model_decision_and_flags_ambiguous_addresses(tmp_path):
    cards = [
        {"card_id": i, **normalize_card({"name": "Клуб", "address": address})}
        for i, address in enumerate(["ул. Марата, 15", "ул. Марата, 16", None,
                                     "ул. Марата, 15 | ул. Марата, 16", "ул. Марата, 18",
                                     "ул. Марата, 15"])
    ]
    predictions = tmp_path / "results.jsonl"
    review = tmp_path / "review.csv"
    labels = ["different_branch"] * 3 + ["unclear", "same_location"]
    write_requests(predictions, [
        {"left_id": 0, "right_id": i, "label": label} for i, label in enumerate(labels, 1)
    ])
    run_candidates.write_review(cards, predictions, review)
    with review.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert [(r["right_id"], r["label"], r["review_reasons"]) for r in rows] == [
        ("2", "different_branch", "missing_address"),
        ("3", "different_branch", "multiple_addresses"),
        ("4", "unclear", "unclear"),
        ("5", "same_location", "same_location"),
    ]
    assert rows[1]["right_address"] == "улица марата, 15 | улица марата, 16"


def test_cli_offline_sample_and_all_share_cache(tmp_path, monkeypatch):
    predict = Mock(return_value=answer("uncertain"))
    monkeypatch.setattr(llm, "classify_pair", predict)
    monkeypatch.setattr(run_candidates, "OUTPUT", tmp_path)
    run_candidates.main([])
    predict.assert_not_called()
    run_candidates.main(["--classify", "sample"])
    assert predict.call_count == 3
    assert not (tmp_path / "review.csv").exists()
    run_candidates.main(["--classify", "all"])
    assert (tmp_path / "review.csv").exists()
    candidates = read_rows(tmp_path / "candidates.jsonl")
    results = read_rows(tmp_path / "predictions.jsonl")
    assert len(candidates) == len(results) == predict.call_count
    assert all(row in results for row in read_rows(tmp_path / "sample_predictions.jsonl"))
