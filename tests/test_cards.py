from copy import deepcopy
from pathlib import Path

import pytest

from src.matcher.cards import prepare_cards


def row(query="c01", url="https://2gis.ru/firm/1", address="ул. Седова 11", domain="fit.test"):
    """Одна тестовая запись с названиями столбцов из CSV."""
    return {
        "company_id": query,
        "название": "Клуб",
        "собственный домен": domain,
        "адрес точки": address,
        "город": "СПб",
        "график": "09:00-21:00",
        "услуги": "Бассейн",
        "URL": url,
        "дата": "09.12.26",
        "источник": "2gis",
    }


def test_empty_input():
    assert prepare_cards([]) == ([], [])


def test_same_row_twice_retains_both_sources_and_one_query():
    original = row()
    (card,), (issue,) = prepare_cards([original, original.copy()])
    assert card["flags"] == ["duplicate"]
    assert card["query_ids"] == ["c01"]
    assert card["norm"]["own_domain"] == "fit.test"
    assert card["raw"] == {
        "company_id": "c01", "name": "Клуб", "own_domain": "fit.test",
        "address": "ул. Седова 11", "city": "СПб", "schedule": "09:00-21:00",
        "services": "Бассейн", "url": original["URL"], "scraped_at": "09.12.26",
        "source": "2gis",
    }
    assert card["norm"]["city"] == "санкт-петербург"
    assert issue["sources"] == [{"row_number": i, "raw": original} for i in (1, 2)]


def test_conflicting_domains_keep_originals_without_mutating_input():
    rows = [row(), row(query="c20", domain="other.test")]
    before = deepcopy(rows)
    (card,), (issue,) = prepare_cards(iter(rows))
    assert rows == before
    assert card["card_id"] == issue["card_id"] == rows[0]["URL"]
    assert card["query_ids"] == ["c01", "c20"]
    assert card["norm"]["own_domain"] is None
    assert card["flags"] == issue["flags"] == ["duplicate", "domain_conflict"]
    assert [s["raw"] for s in issue["sources"]] == before


@pytest.mark.parametrize("other", ["https://www.fit.test/path", "", None])
def test_equivalent_or_missing_domain_is_not_a_conflict(other):
    (card,), _ = prepare_cards([row(domain=other), row()])
    assert card["flags"] == ["duplicate"]
    assert card["norm"]["own_domain"] == "fit.test"


@pytest.mark.parametrize("address", ["", None, "  | "])
def test_missing_address(address):
    (card,), (issue,) = prepare_cards([row(address=address)])
    assert card["norm"]["address"] is None
    assert card["flags"] == issue["flags"] == ["missing_address"]


def test_two_branches_for_one_query():
    rows = [row(), row(url="https://2gis.ru/firm/2", address="ул. Седова 15")]
    cards, issues = prepare_cards(rows)
    assert [c["card_id"] for c in cards] == [r["URL"] for r in rows]
    assert [c["query_ids"] for c in cards] == [["c01"], ["c01"]]
    assert issues == []


def test_same_url_different_raw_addresses_cannot_share_card_id():
    with pytest.raises(ValueError, match="не уникален"):
        prepare_cards([row(), row(address="ул. Седова, д. 11")])


@pytest.mark.parametrize("bad_row", [row(url=" "), row(query=""), {"company_id": "c01"}])
def test_invalid_identity(bad_row):
    with pytest.raises(ValueError, match="Запись 1"):
        prepare_cards([bad_row])


def test_db_ids_and_raw_files_are_distinct_from_card_id():
    url = "https://2gis.ru/firm/70000001007231799"
    rows = [
        {"id": 2, "company_id": "c01", "own_domain": "afitness.ru", "raw_file": "a.json"},
        {"id": 95, "company_id": "c20", "own_domain": "fitnessplazaspb.ru", "raw_file": "b.json"},
    ]
    for item in rows:
        item.update(url=url, address="улица Марата, 5-7/21", source="2gis", name="A-Fitness")
    before = deepcopy(rows)
    cards, issues = prepare_cards(rows)
    assert rows == before
    assert (cards, issues) == prepare_cards(rows)
    assert len(cards) == len(issues) == 1
    assert cards[0]["card_id"] == url
    assert cards[0]["query_ids"] == ["c01", "c20"]
    assert cards[0]["norm"]["own_domain"] is None
    assert "domain_conflict" in issues[0]["flags"]
    assert [s["db_id"] for s in issues[0]["sources"]] == [2, 95]
    assert [s["raw"] for s in issues[0]["sources"]] == before


def test_address_variants_on_official_pages():
    rows = [
        {"company_id": "c05", "url": "https://fitground.ru/", "name": "FitGround",
         "address": "ул. Седова 11 | ул. Седова, д. 11", "source": "official_website"},
        {"company_id": "c01", "url": "https://afitness.ru/", "name": "A-Fitness",
         "address": "ул. Марата 5 | ул. Некрасова 8", "source": "official_website"},
    ]
    (club, network), (issue,) = prepare_cards(rows)
    assert club["norm"]["address"] == "улица седова, 11"
    assert not club["flags"]
    assert network["flags"] == ["multiple_addresses"]
    assert issue["card_id"] == network["url"]


def test_parser_and_json_export(tmp_path):
    import json
    from scripts.prepare_cards import read_raw, save_json

    fixtures = Path(__file__).parent / "fixtures"
    companies = tmp_path / "companies.csv"
    companies.write_text("company_id,name,city,website\nc01,Example,СПб,example.test\n",
                         encoding="utf-8")
    inputs = [companies, *fixtures.glob("*.json")]
    before = [p.read_bytes() for p in inputs]
    rows = read_raw(fixtures, companies)
    cards, issues = prepare_cards(rows)
    assert len(cards) == len({c["card_id"] for c in cards}) == 3
    assert (cards, issues) == prepare_cards(read_raw(fixtures, companies))
    assert before == [p.read_bytes() for p in inputs]
    output = tmp_path / "result" / "cards.json"
    save_json(output, cards)
    exported = json.loads(output.read_text(encoding="utf-8"))
    assert exported[0]["raw"]["scraped_at"] == rows[0]["scraped_at"].isoformat()


def test_db_shaped_batch_with_one_repeat():
    rows = [
        {"url": f"https://example.test/{n}", "company_id": "c01", "id": n,
         "address": f"ул. Седова, {n}", "source": "2gis"}
        for n in range(1, 148)
    ]
    rows.append({**rows[0], "id": 148, "company_id": "c20"})
    cards, issues = prepare_cards(rows)
    assert len(rows) == 148
    assert len(cards) == len({card["card_id"] for card in cards}) == 147
    assert [s["db_id"] for s in issues[0]["sources"]] == [1, 148]
    assert (cards, issues) == prepare_cards(rows)
