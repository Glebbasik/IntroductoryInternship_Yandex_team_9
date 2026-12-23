import json

from scripts import run_fetch
from src.collector.storage import save_raw_response


def test_saved_raw_response_includes_original_json_payload(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    file_path = save_raw_response(
        "c01",
        "2gis",
        {
            "url": "2gis://search?q=Example",
            "final_url": "https://catalog.api.2gis.ru/3.0/items",
            "http_status": 200,
            "raw_content": '{"result":{"items":[]}}',
            "json_data": {"result": {"items": [{"id": "123"}]}},
        },
    )

    saved_data = json.loads(file_path.read_text(encoding="utf-8"))
    assert saved_data["raw_content"] == '{"result":{"items":[]}}'
    assert saved_data["json_data"] == {"result": {"items": [{"id": "123"}]}}


def test_website_fetch_saves_raw_without_creating_extracted_csv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fetch_calls = []

    def fake_fetch_page(url):
        fetch_calls.append(url)
        return {
            "url": url,
            "final_url": url + "/",
            "http_status": 200,
            "raw_content": "<html><body>Raw HTML</body></html>",
            "error": None,
        }

    monkeypatch.setattr(run_fetch, "fetch_page", fake_fetch_page)
    company = {
        "company_id": "c01",
        "name": "Example Fitness",
        "city": "Санкт-Петербург",
        "website": "example-fitness.test",
    }

    first_status = run_fetch.process_website(company)
    second_status = run_fetch.process_website(company)

    raw_files = list((tmp_path / "data" / "raw").glob("*.json"))
    saved_data = json.loads(raw_files[0].read_text(encoding="utf-8"))
    assert first_status == "raw_saved"
    assert second_status == "raw_exists"
    assert fetch_calls == ["https://example-fitness.test"]
    assert saved_data["raw_content"] == "<html><body>Raw HTML</body></html>"
    assert not (tmp_path / "data" / "extracted_websites.csv").exists()


def test_twogis_fetch_saves_response_without_writing_parsed_cards(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def fake_fetch_twogis_cards(**kwargs):
        return (
            [{"название": "Parsed card should not be written here"}],
            {
                "url": "2gis://search?q=Example Fitness Санкт-Петербург",
                "final_url": "https://catalog.api.2gis.ru/3.0/items",
                "http_status": 200,
                "raw_content": '{"result":{"items":[{"id":"123"}]}}',
                "json_data": {"result": {"items": [{"id": "123"}]}},
                "error": None,
            },
        )

    monkeypatch.setattr(run_fetch, "fetch_twogis_cards", fake_fetch_twogis_cards)
    company = {
        "company_id": "c01",
        "name": "Example Fitness",
        "city": "Санкт-Петербург",
        "website": "example-fitness.test",
    }

    status = run_fetch.process_twogis(company, "test-api-key")

    raw_files = list((tmp_path / "data" / "raw").glob("*.json"))
    saved_data = json.loads(raw_files[0].read_text(encoding="utf-8"))
    assert status == "raw_saved"
    assert saved_data["json_data"]["result"]["items"][0]["id"] == "123"
    assert not (tmp_path / "data" / "extracted_websites.csv").exists()


def test_catalog_error_does_not_expose_key_or_block_retry(tmp_path, monkeypatch, capsys):
    from unittest.mock import Mock
    import requests

    monkeypatch.chdir(tmp_path)
    secret = "example-secret-for-test"
    company = {"company_id": "c01", "name": "Клуб", "city": "СПб"}
    url = f"https://catalog.api.2gis.ru/3.0/items?key={secret}"
    bad = Mock(status_code=200, ok=True, text="invalid", url=url)
    good = Mock(status_code=200, ok=True, text='{"result":{"items":[]}}', url=url)
    request = Mock(side_effect=[requests.ConnectionError(url), bad, good])
    monkeypatch.setattr(requests, "get", request)
    assert run_fetch.process_twogis(company, secret) == "failed"
    assert run_fetch.process_twogis(company, secret) == "failed"
    assert run_fetch.process_twogis(company, secret) == "raw_saved"
    assert run_fetch.process_twogis(company, secret) == "raw_exists"
    assert request.call_count == 3
    assert secret not in capsys.readouterr().out
    for path in (tmp_path / "data").rglob("*"):
        if path.is_file():
            assert secret not in path.read_text(encoding="utf-8")


def test_catalog_city_takes_priority_and_full_website_is_parsed():
    from src.collector.twogis import build_twogis_cards

    payload = {"result": {"items": [{
        "id": "123", "adm_div": [{"name": "Москва", "type": "city"}],
    }]}}
    card, = build_twogis_cards(payload, "Test", "СПб", "https://www.example.org/contacts")
    assert card["город"] == "Москва"
    assert card["собственный домен"] == "example.org"
