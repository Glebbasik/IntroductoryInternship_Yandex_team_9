"""Проверки загрузчика без сети и настоящего ключа 2ГИС."""

import json
from unittest.mock import Mock

import pytest
import requests

from scripts import expand_spb, run_2gis, run_fetch
from src.collector import fetcher, twogis
from src.collector.storage import _raw_file_path

KEY = "test-key-not-for-network"
COMPANY = {"company_id": "c01", "name": "Клуб", "city": "СПб", "website": "example.test"}


def page(item_id, total=1):
    return Mock(status_code=200, text=json.dumps({
        "result": {"total": total, "items": [{"id": item_id, "name": "Клуб"}]},
        "echo": KEY,
    }))


@pytest.fixture
def get(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    request = Mock()
    monkeypatch.setattr(requests, "get", request)
    return request


def test_main_search_and_legacy_import_share_cache(get):
    get.return_value = page("123")
    assert run_fetch.process_twogis(COMPANY, KEY) == "raw_saved"
    get.assert_called_once_with(
        twogis.TWOGIS_ITEMS_URL,
        params={"q": "Клуб СПб", "key": KEY, "fields": fetcher.TWOGIS_FIELDS, "page_size": 5},
        timeout=15, allow_redirects=True,
    )
    path = _raw_file_path("c01", "2gis://search?q=Клуб СПб", "2gis")
    assert KEY not in path.read_text(encoding="utf-8")
    cards, raw = twogis.fetch_twogis_cards("c01", "Клуб", "СПб", api_key=KEY)
    assert raw is None
    assert cards[0]["URL"] == "https://2gis.ru/firm/123"
    assert run_fetch.process_twogis(COMPANY, "") == "raw_exists"
    assert get.call_count == 1


def test_missing_key_skips_request(get, monkeypatch):
    monkeypatch.delenv("TWOGIS_API_KEY", raising=False)
    assert fetcher.fetch_twogis_cards("c01", "Клуб") == ([], None)
    assert run_fetch.process_twogis(COMPANY, "") == "no_key"
    get.assert_not_called()


def test_pagination_reuses_each_page(get, monkeypatch):
    monkeypatch.setattr(run_2gis.time, "sleep", lambda seconds: None)
    get.side_effect = [page("1", 2), page("2", 2)]
    run_2gis.collect(COMPANY, KEY)
    run_2gis.collect(COMPANY, KEY)
    assert get.call_count == 2
    for i, call in enumerate(get.call_args_list, start=1):
        params = call.kwargs["params"]
        assert params["page"] == i and params["page_size"] == 10
        assert params["type"] == "branch" and call.kwargs["timeout"] == 20
        url = f"2gis://branches?q=Клуб СПб&page={i}&page_size=10"
        path = _raw_file_path("c01", url, "2gis")
        assert KEY not in path.read_text(encoding="utf-8")


def test_expansion_preserves_budget_and_redirect_policy(get, monkeypatch):
    monkeypatch.setenv("TWOGIS_API_KEY", KEY)
    get.return_value = page("123")
    client = expand_spb.Client(1)
    params = {"q": "Клуб", "page": 1}
    assert client.get(params)["items"][0]["id"] == "123"
    assert client.get(params) is None
    assert "key" not in params
    get.assert_called_once_with(
        fetcher.TWOGIS_ITEMS_URL, params={**params, "key": KEY}, timeout=25, allow_redirects=False,
    )


def test_api_error_is_redacted_and_can_be_retried(get, tmp_path):
    get.side_effect = [Mock(status_code=403, text="Access denied " + KEY), page("1")]
    assert run_fetch.process_twogis(COMPANY, KEY) == "failed"
    for path in (tmp_path / "data").rglob("*"):
        if path.is_file():
            assert KEY not in path.read_text(encoding="utf-8")
    assert "403" in (tmp_path / "data/search_log.csv").read_text(encoding="utf-8")
    assert run_fetch.process_twogis(COMPANY, KEY) == "raw_saved"
    assert get.call_count == 2


def test_html_redirect_and_request_settings(get):
    get.return_value = Mock(
        status_code=200, text="<html>Клуб</html>", apparent_encoding="utf-8",
        url="https://example.test/contacts",
    )
    result = fetcher.fetch_page("https://example.test")
    assert result["final_url"] == "https://example.test/contacts"
    assert result["raw_content"] == "<html>Клуб</html>"
    assert get.call_args.kwargs["timeout"] == 15
    assert get.call_args.kwargs["allow_redirects"] is True
    assert "User-Agent" in get.call_args.kwargs["headers"]
