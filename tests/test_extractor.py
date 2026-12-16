import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from scripts.run_extract import collect_cards
from src.extractor.extractor import (
    build_card_key,
    is_catalog_domain,
    parse_raw_file,
    resolve_own_domain,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
COMPANIES = {
    "c01": {"name": "A-Fitness", "city": "Санкт-Петербург", "website": "afitness.ru"},
}


def test_parse_saved_website_sample():
    cards = parse_raw_file(FIXTURES_DIR / "official_website.json", COMPANIES)

    assert len(cards) == 1
    card = cards[0]
    assert card.company_id == "c01"
    assert card.source == "official_website"
    assert card.raw_file.endswith("official_website.json")
    assert card.own_domain == "example-fitness.test"
    assert "Example Fitness" in card.name
    assert "Марата" in card.address
    assert "Санкт-Петербург" in card.city
    assert "07:00-23:00" in card.schedule
    assert card.url == "https://example-fitness.test/"
    assert card.scraped_at == datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def test_parse_saved_2gis_sample_keeps_only_company_domain():
    companies = {
        "c01": {
            "name": "Example Fitness",
            "city": "Санкт-Петербург",
            "website": "example-fitness.test",
        }
    }
    cards = parse_raw_file(FIXTURES_DIR / "twogis.json", companies)

    assert len(cards) == 2
    assert [card.own_domain for card in cards] == [
        "example-fitness.test",
        "example-fitness.test",
    ]
    assert all(not is_catalog_domain(card.own_domain) for card in cards)
    assert cards[0].url == "https://2gis.ru/firm/70000000000000001"
    assert "Марата" in cards[0].address
    assert cards[0].schedule == "Пн: 07:00-23:00"


def test_failed_or_broken_raw_files_are_skipped(tmp_path):
    failed_http = tmp_path / "failed.json"
    failed_http.write_text(
        json.dumps(
            {
                "company_id": "c01",
                "source": "official_website",
                "http_status": 403,
                "raw_content": "Forbidden",
            }
        ),
        encoding="utf-8",
    )
    broken_json = tmp_path / "broken.json"
    broken_json.write_text("{not a json", encoding="utf-8")

    assert parse_raw_file(failed_http, COMPANIES) == []
    assert parse_raw_file(broken_json, COMPANIES) == []
    assert resolve_own_domain("2gis.ru", "afitness.ru") == "afitness.ru"
    assert resolve_own_domain("vk.com", "2gis.ru") is None


def test_raw_json_fields_are_left_unchanged_in_fixture():
    with open(FIXTURES_DIR / "twogis.json", encoding="utf-8") as file:
        raw_data = json.load(file)

    payload = json.loads(raw_data["raw_content"])
    assert payload["result"]["items"][0]["unrecognized_field"] == "preserved in source"


def test_html_page_with_unlinked_multiple_addresses_is_kept_as_one_card(tmp_path):
    raw_path = tmp_path / "multi_address_page.json"
    raw_path.write_text(
        json.dumps(
            {
                "company_id": "c01",
                "source": "official_website",
                "url": "https://example-fitness.test/",
                "http_status": 200,
                "raw_content": (
                    "<html><head><title>Example Fitness</title></head><body>"
                    "Наши клубы: ул. Марата, 5 и ул. Некрасова, 8"
                    "</body></html>"
                ),
            }
        ),
        encoding="utf-8",
    )

    cards = parse_raw_file(raw_path, COMPANIES)

    assert len(cards) == 1
    assert " | " in cards[0].address


def test_card_key_uses_stable_company_source_and_url():
    key = build_card_key("c01", "2gis", "https://2gis.ru/firm/1")

    assert key == build_card_key("c01", "2gis", "https://2gis.ru/firm/1")
    assert key != build_card_key("c02", "2gis", "https://2gis.ru/firm/1")
    assert key != build_card_key("c01", "official_website", "https://2gis.ru/firm/1")


def test_collect_cards_deduplicates_repeated_raw_files(tmp_path):
    shutil.copy(FIXTURES_DIR / "twogis.json", tmp_path / "first.json")
    shutil.copy(FIXTURES_DIR / "twogis.json", tmp_path / "second.json")
    companies = {
        "c01": {
            "name": "Example Fitness",
            "city": "Санкт-Петербург",
            "website": "example-fitness.test",
        }
    }

    rows, files_count = collect_cards(tmp_path, companies)

    assert files_count == 2
    assert len(rows) == 2
    assert len({row["card_key"] for row in rows}) == 2
    assert {row["raw_file"] for row in rows} == {str(tmp_path / "first.json")}
