import json

from scripts import run_fetch
from src.extractor.extractor import parse_raw_file


def test_yandex_roundtrip(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    company = {
        "company_id": "c01",
        "name": "Клуб",
        "website": "other.ru",
    }

    item = {
        "type": "business",
        "id": "123",
        "title": "Клуб",
        "categories": [{"class": "fitness"}],
        "compositeAddress": {
            "locality": "Санкт-Петербург",
            "street": "Садовая",
            "house": "7",
        },
    }

    data = {"stack": [{"results": {"items": [item, item]}}]}

    html = f'<script class="state-view">{json.dumps(data)}</script>'

    monkeypatch.setattr(run_fetch, "fetch_page", lambda url: {
        "url": url,
        "http_status": 200,
        "raw_content": html,
        "error": None,
    })

    assert run_fetch.process_yandex(company) == "raw_saved"
    assert run_fetch.process_yandex(company) == "raw_exists"

    path, = (tmp_path / "data/raw").glob("*.json")
    card, = parse_raw_file(path, {"c01": company})

    assert card.source == "yandex_maps"
    assert card.address == "Садовая, 7"
    assert card.own_domain is None