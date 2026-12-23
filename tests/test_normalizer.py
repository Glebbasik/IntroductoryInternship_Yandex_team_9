import csv
from pathlib import Path

import pytest

from src.normalizer import normalize_card

CSV_PATH = Path(__file__).parents[1] / "data" / "extracted_websites.csv"


def test_card_contract_and_original_values():
    card = {
        "name": "FitGround, фитнес-клуб",
        "own_domain": "https://www.FitGround.ru/contacts/",
        "city": "г. Санкт-Петербург",
        "address": "ул. Седова, д. 11",
    }
    original = card.copy()
    result = normalize_card(card)
    assert card == original
    assert result == {
        "raw": original,
        "norm": {
            "name": "fitground, фитнес-клуб",
            "own_domain": "fitground.ru",
            "city": "санкт-петербург",
            "address": "улица седова, 11",
        },
        "flags": [],
    }


def test_names_keep_category_and_branch():
    names = ' «СЕВЕР» , спортивный   клуб | "Север", спортивный клуб | “Север”, кафе – столовая '
    card = normalize_card({"name": names})
    assert card["raw"]["name"] == names
    assert card["norm"]["name"] == '"север", спортивный клуб | "север", кафе-столовая'
    assert normalize_card({"name": "GW Fitness Купчино"})["norm"]["name"] == "gw fitness купчино"


def test_site_is_independent_of_card_url():
    card = {"url": "https://2gis.ru/firm/12345"}
    assert normalize_card(card)["norm"]["own_domain"] is None
    card["own_domain"] = "https://WWW.FitGround.Ru:443/contacts/?ref=2gis#map | fitground.ru"
    assert normalize_card(card)["norm"]["own_domain"] == "fitground.ru"


@pytest.mark.parametrize("value", [
    "https://2gis.ru/firm/12345", "www.yandex.ru/maps/", "maps.yandex.ru",
    "spb.zoon.ru", "https://vk.com/club1", "ya.ru | 2gis.com", "https://[broken",
])
def test_non_company_domains(value):
    assert normalize_card({"own_domain": value})["norm"]["own_domain"] is None


def test_domains_keep_distinct_sites_and_unify_idn():
    sites = "спорт-гараж.рф | xn----8sbakr7bgjddo.xn--p1ai | 2gis.ru | club.fitground.ru"
    assert normalize_card({"own_domain": sites})["norm"]["own_domain"] == (
        "спорт-гараж.рф | club.fitground.ru"
    )


def test_city_variants():
    city = " СПб | г. Санкт-Петербург | Санкт-Петербург | санкт петербург | г.Мурино "
    result = normalize_card({"city": city})
    assert result["raw"]["city"] == city
    assert result["norm"]["city"] == "санкт-петербург"


@pytest.mark.parametrize("city", ["Москва", "МСК", "г. Мурино", "Казань | Тула", "Санкт-Петербургский"])
def test_other_city_is_skipped(city):
    assert normalize_card({"city": city, "address": "ул. Седова, 11"}) is None


@pytest.mark.parametrize("city", ["СПб", "город Санкт-Петербург", "Россия, г. Санкт-Петербург"])
def test_city_without_address_is_kept(city):
    result = normalize_card({"город": city})
    assert result["norm"]["city"] == "санкт-петербург"
    assert result["flags"] == ["missing_address"]


@pytest.mark.parametrize("address", ["г. Мурино, ул. Шувалова, 6", "Казань, ул. Седова, 11"])
def test_search_city_does_not_override_an_explicit_foreign_address(address):
    assert normalize_card({"city": "СПб", "address": address}) is None


@pytest.mark.parametrize(("address", "expected"), [
    ("Седова ул., дом 11", "улица седова, 11"),
    ("СПб, ул.Седова, д.11", "улица седова, 11"),
    ("пр-т Ветеранов 167 к. 1 | Ветеранов проспект, 167к1", "проспект ветеранов, 167 корпус 1"),
    ("ул. Политехническая 17к2стр1 лит.Б", "улица политехническая, 17 корпус 2 строение 1 литера б"),
    ("Ново‑Рыбинская улица, 19–21", "улица ново-рыбинская, 19-21"),
    ("ул. Марата, д. 5-7 / 21", "улица марата, 5-7/21"),
    ("ул. 1я Красноармейская, 15а", "улица 1-я красноармейская, 15а"),
    ("8 Марта ул., 17", "улица 8 марта, 17"),
    ("ул. Седова, 11, офис 5", "улица седова, 11 офис 5"),
    ("ул. Седова, 11Б лит. Б", "улица седова, 11б литера б"),
])
def test_address_equivalents(address, expected):
    card = normalize_card({"address": address, "city": "Санкт-Петербург"})
    assert card["norm"]["address"] == expected
    assert card["flags"] == []


def test_different_buildings_do_not_merge():
    values = ["11", "12", "11А", "11Б", "11/2", "11 к1", "11 к2", "11 ст1", "11 стр.2",
              "11 лит.А", "11 лит.Б"]
    addresses = " | ".join(f"ул. Седова, {part}" for part in values)
    result = normalize_card({"address": addresses + " | улица Седова 11 корпус 1"})
    assert result["flags"] == ["multiple_addresses"]
    assert len(result["norm"]["address"].split(" | ")) == len(values)


def test_same_street_in_different_cities():
    result = normalize_card({
        "city": "Москва | СПб",
        "address": "Москва, ул. Седова, 11 | Санкт-Петербург, ул. Седова, 11",
    })
    assert "Москва" in result["raw"]["address"]
    assert result["norm"]["address"] == "улица седова, 11"
    assert result["flags"] == []


@pytest.mark.parametrize("empty", [None, "", "   ", " |  | "])
def test_missing_values(empty):
    result = normalize_card({"address": empty, "name": empty, "city": empty})
    assert result["raw"]["address"] == empty
    assert result["norm"] == dict.fromkeys(["name", "city", "address", "own_domain"])
    assert result["flags"] == ["missing_address"]
    assert normalize_card({})["norm"] == result["norm"]


def test_current_export_and_idempotence():
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 148
    websites = {}
    skipped = []
    for row in rows:
        result = normalize_card(row)
        if result is None:
            skipped.append((row["company_id"], row["источник"]))
            continue
        assert result["norm"]["city"] == "санкт-петербург"
        assert result["raw"] == {
            "name": row["название"], "city": row["город"],
            "own_domain": row["собственный домен"], "address": row["адрес точки"],
        }
        assert normalize_card(result) == result
        repeated = normalize_card(result["norm"])
        assert repeated["norm"] == result["norm"]
        assert repeated["flags"] == result["flags"]
        if row["источник"] == "official_website":
            websites[row["company_id"]] = result

    assert skipped == [("c02", "official_website")]
    assert websites["c05"]["norm"]["address"] == "улица седова, 11"
    assert websites["c05"]["flags"] == []
    assert websites["c22"]["norm"]["address"] == "улица меркурьева, 7"
    assert websites["c17"]["flags"] == []
    assert websites["c01"]["flags"] == ["multiple_addresses"]
    assert "улица марата, 5/21" in websites["c01"]["norm"]["address"]
    assert "мурино" not in websites["c01"]["norm"]["address"]
    assert "балашиха" not in websites["c01"]["norm"]["address"]
    assert websites["c03"]["flags"] == ["missing_address"]
