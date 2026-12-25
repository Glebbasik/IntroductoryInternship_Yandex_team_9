import json
import logging
from math import comb

import pytest

from scripts import run_candidates
from src.matcher.candidates import build_pairs
from src.normalizer import normalize_card


def card(card_id, **fields):
    return {"card_id": card_id, **normalize_card(fields)}


def test_domain_alone_selects_same_source_without_classifying():
    left = card(8, own_domain="https://www.example.ru/contacts/")
    right = card(3, own_domain="example.ru", city="СПб")
    left["source"] = right["source"] = "2gis"
    left["company_id"], right["company_id"] = "c01", "c02"
    assert build_pairs([left, right]) == [
        {"left_id": 3, "right_id": 8, "reasons": ["same_domain"]}
    ]


@pytest.mark.parametrize("empty", [None, "", "  ", " | ", "maps.yandex.ru", "2gis.ru"])
def test_empty_fields_and_company_id_are_not_evidence(empty):
    cards = [card(i, own_domain=empty, name="Север") for i in [3, 5]]
    for item in cards:
        item["company_id"] = "c04"
    assert build_pairs(cards) == []


@pytest.mark.parametrize(("name1", "name2"), [
    ("Север, спортивный клуб", "Север, кафе-столовая"),
    ("Star Fitness", "StarFitness"),
    ("Фитнес-клубы A-Fitness", "A-fitness, фитнес-клуб"),
    ("Фитнес-проект | GW Fitness Купчино", "GW Fitness"),
])
def test_similar_names_require_a_common_city(name1, name2):
    left = card("b", name=name1, city="Мурино | СПб")
    right = card("a", name=name2, city="г. Санкт-Петербург")
    assert build_pairs([left, right]) == [
        {"left_id": "a", "right_id": "b", "reasons": ["similar_name_city"]}
    ]
    # Проверяем само правило отбора независимо от географического фильтра загрузчика.
    right["norm"]["city"] = "москва"
    assert build_pairs([left, right]) == []


def test_generic_category_is_not_a_name_match():
    assert build_pairs([
        card(1, name="Метеор фитнес-клуб", city="СПб"),
        card(2, name="Север фитнес-клуб", city="СПб"),
    ]) == []


def test_street_and_house_use_every_address_and_keep_details_for_model():
    left = card(1, address="пр-т Ветеранов 167 к1 | ул. 8 Марта, 11/2")
    right = card(2, address="8 Марта улица, д. 11/2 корп. 2")
    assert build_pairs([left, right]) == [
        {"left_id": 1, "right_id": 2, "reasons": ["same_street_house"]}
    ]
    assert left["flags"] == ["multiple_addresses"]
    assert right["norm"]["address"].endswith("корпус 2")


@pytest.mark.parametrize("other", [
    "ул. Седова, 12", "ул. Седова, 11а", "ул. Седова, 11/2", "ул. Седова", "ул. Марата, 11",
])
def test_partial_address_is_not_enough(other):
    assert build_pairs([card(1, address="ул. Седова, 11"), card(2, address=other)]) == []


def test_repeated_keys_and_reversed_input_give_one_pair_with_all_reasons():
    fields = dict(
        name="StarFitness | Star-Fitness", own_domain="starfitclub.ru | example.org",
        city="СПб | Москва", address="проспект Ветеранов 167 к. 1",
    )
    left, right = card(2, **fields), card(10, **fields)
    expected = [{
        "left_id": 2, "right_id": 10,
        "reasons": ["same_domain", "similar_name_city", "same_street_house"],
    }]
    assert build_pairs([right, left, right]) == build_pairs([left, right]) == expected


def test_empty_and_singleton():
    assert build_pairs([]) == []
    assert build_pairs([card(1, own_domain="a.ru")]) == []


def test_loader_filters_cities_before_merging_urls(tmp_path):
    source = tmp_path / "cards.csv"
    source.write_text(
        "URL,источник,город,адрес точки\n"
        "https://club.ru,official_website,Москва,ул. Садовая 4\n"
        "https://club.ru,official_website,СПб,ул. Седова 11\n"
        "https://another.ru,official_website,,ул. Седова 11\n",
        encoding="utf-8",
    )
    kept, = run_candidates.load_cards(source)
    assert kept["card_id"] == 2
    assert kept["raw"]["city"] == "СПб"
    assert kept["norm"]["address"] == "улица седова, 11"


def test_export_has_unique_cards_and_candidates(caplog):
    cards = run_candidates.load_cards(run_candidates.CSV_PATH)
    assert len(cards) == 146
    assert all(item["norm"]["city"] == "санкт-петербург" for item in cards)
    assert 2 not in {item["card_id"] for item in cards}
    total = comb(len(cards), 2)
    assert total == 10585
    repeated = [item for item in cards if item["url"].endswith("/70000001007231799")]
    assert len(repeated) == 1
    assert repeated[0]["norm"]["own_domain"] is None
    assert set(repeated[0]["raw"]["own_domain"].split(" | ")) == {"afitness.ru", "fitnessplazaspb.ru"}
    with caplog.at_level(logging.INFO):
        pairs = build_pairs(cards)
    assert 0 < len(pairs) < total
    assert f"возможных пар={total}, кандидатов={len(pairs)}, доля={len(pairs)/total:.2%}" in caplog.text
    ids = [(pair["left_id"], pair["right_id"]) for pair in pairs]
    assert all(left < right for left, right in ids)
    assert len(ids) == len(set(ids))
    assert all(pair["reasons"] and len(pair["reasons"]) == len(set(pair["reasons"])) for pair in pairs)


def test_control_pairs_reach_classifier_once(tmp_path, monkeypatch):
    received = []

    def spy(request, *, config):
        received.append(request)
        return {"label": "uncertain", "reason": "Нет данных"}

    monkeypatch.setattr(run_candidates, "OUTPUT", tmp_path)
    monkeypatch.setattr("src.matcher.batch.check_model", lambda config: None)
    monkeypatch.setattr("src.matcher.llm.classify_pair", spy)
    run_candidates.main(["--classify", "sample"])
    sample = (tmp_path / "sample.jsonl").read_text(encoding="utf-8").splitlines()
    all_pairs = (tmp_path / "candidates.jsonl").read_text(encoding="utf-8").splitlines()
    assert set(sample) <= set(all_pairs)
    assert [json.loads(line) for line in sample] == received
    star, branches, north = received
    assert star["reasons"] == ["same_domain", "similar_name_city", "same_street_house"]
    assert {star[side]["source"] for side in ("left", "right")} == {"official_website", "2gis"}
    for side in ("left", "right"):
        assert star[side]["norm"]["address"] == "проспект ветеранов, 167 корпус 1"
        assert "starfitness" in star[side]["norm"]["name"]
        assert "a-fitness" in branches[side]["norm"]["name"]
    assert branches["left"]["norm"]["address"] != branches["right"]["norm"]["address"]
    assert "спортивный клуб" in north["left"]["norm"]["name"]
    assert "кафе-столовая" in north["right"]["norm"]["name"]
