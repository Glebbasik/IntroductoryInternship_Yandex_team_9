"""Ошибки источников, повреждения и смешение входных файлов."""

import json

import pytest

from scripts import run_fetch, run_matching
from src.matcher.candidates import build_pairs
from src.matcher.incremental import update_state


def test_conflicting_card_ids():
    card = {"card_id": "a", "norm": {"own_domain": "a.ru"}}
    with pytest.raises(ValueError, match="card_id"):
        build_pairs([card, dict(card, norm={"own_domain": "b.ru"})])


def test_invalid_company_id(tmp_path):
    path = tmp_path / "companies.csv"
    path.write_text("company_id,name\nc01,A\nc01,B\n", encoding="utf-8")
    with pytest.raises(ValueError, match="company_id"):
        run_fetch.load_companies(path)


def test_empty_200_is_failure_and_can_be_retried(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    company = dict(company_id="c01", name="Test", website="example.test")
    contents = iter(["  ", "<html>OK</html>"])
    monkeypatch.setattr(run_fetch, "fetch_page", lambda url: dict(
        url=url, raw_content=next(contents), http_status=200, error=None))
    assert run_fetch.process_website(company) == "failed"
    assert "Пустой ответ" in (tmp_path / "data/search_log.csv").read_text(encoding="utf-8")
    assert run_fetch.process_website(company) == "raw_saved"
    assert run_fetch.process_website(company) == "raw_exists"


def test_map_error_is_logged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_fetch, "fetch_page", lambda url: dict(
        url=url, raw_content="", http_status=503, error=None))
    assert run_fetch.process_yandex(dict(company_id="c01", name="Test")) == "failed"
    text = (tmp_path / "data/search_log.csv").read_text(encoding="utf-8")
    assert "yandex_maps" in text and "503" in text


@pytest.mark.parametrize("bad", ["", "wrong,column\na,b", "company_id,url,city,address\na,b",
                                 "company_id,url,city,address,url\na,b,c,d,e"])
def test_bad_csv_before_normalization(tmp_path, bad):
    path = tmp_path / "bad.csv"
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError, match="CSV"):
        run_matching.prepare_input(path)


@pytest.mark.parametrize("bad", [b"{}\n{", b"[]", b'{"left_id":"a"}'])
def test_bad_jsonl_preserves_previous_report(tmp_path, bad):
    source, report = tmp_path / "broken.jsonl", tmp_path / "report.md"
    source.write_bytes(bad)
    report.write_bytes(b"previous")
    with pytest.raises(ValueError):
        run_matching.run_pipeline(run_matching.DEFAULT_CSV, tmp_path, report, decisions_path=source)
    assert report.read_bytes() == b"previous"
    assert not (tmp_path / "decisions.jsonl").exists()


def test_same_ids_different_nested_cards():
    cards = [{"card_id": "a"}, {"card_id": "b"}]
    pair = {"left_id": "a", "right_id": "b"}
    row = dict(pair, label="different_company", left={"card_id": "a", "address": "stale"})
    with pytest.raises(ValueError, match="снимку"):
        run_matching.validate_decisions([row], cards, [pair])


@pytest.mark.parametrize("field", ["pairs", "decisions"])
def test_corrupted_incremental_state(field):
    cards = [dict(card_id=i, norm={"own_domain": "test.ru"}) for i in ("a", "b")]

    def resolve(current, pending):
        return [dict(p, label="same_branch") for p in pending]

    state, _ = update_state(None, cards, resolve)
    state = json.loads(json.dumps(state))
    state[field].append(dict(state[field][0], left_id="b", right_id="a"))
    with pytest.raises(ValueError, match="состоянии"):
        update_state(state, [], resolve)


def test_duplicate_with_error_is_not_a_successful_answer(tmp_path, monkeypatch):
    import sys
    from scripts import run_evaluation
    from src.analyzer import load_gold

    gold = load_gold(run_matching.DEFAULT_GOLD)
    row = next(row for row in gold if row["expected_label"] == "duplicate")
    source, output = tmp_path / "decisions.jsonl", tmp_path / "report.json"
    source.write_text(json.dumps(dict(row, label="duplicate", error="timeout")), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["run_evaluation", "--decisions", str(source), "--output", str(output)])
    run_evaluation.main()
    report = json.loads(output.read_bytes())
    assert report["counts"]["classified_gold_pairs"] == 0
    assert report["metrics"]["classification_accuracy"]["denominator"] == 0


def test_incremental_retries_and_invalidates_updated_card():
    cards = [dict(card_id=i, norm={"own_domain": "test.ru"}) for i in ("a", "b", "c")]

    def resolve(current, pending):
        return [dict(p, label="different_company") for p in pending]

    state, _ = update_state(None, cards, resolve)
    repeated, stats = update_state(state, cards, lambda *_: pytest.fail("Повторный запрос"))
    assert repeated == state and stats["reused_decisions"] == 3
    changed = dict(cards[0], norm={"own_domain": "other.ru"})
    updated, stats = update_state(state, [changed], resolve)
    assert len(stats["invalidated_pairs"]) == 2
    assert len(updated["pairs"]) == 1 and len(state["pairs"]) == 3


def test_damaged_raw_does_not_count_as_cached(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    url = "https://example.test"
    path = run_fetch._raw_file_path("c01", url)
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"company_id":')
    assert not run_fetch.is_url_saved("c01", url)
