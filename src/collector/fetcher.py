"""Загрузка HTML и ответов API 2ГИС. Записью файлов управляют скрипты запуска."""

import json
import os
from datetime import datetime, timezone

import requests

from src.collector.storage import _raw_file_path, is_url_saved

TWOGIS_ITEMS_URL = "https://catalog.api.2gis.ru/3.0/items"
TWOGIS_FIELDS = "items.address,items.adm_div,items.schedule,items.rubrics,items.contact_groups"


def fetch_page(url: str) -> dict:
    """Скачать HTML официального сайта или страницы поиска Яндекс Карт."""
    try:
        response = requests.get(
            url,
            timeout=15,
            allow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                )
            },
        )

        if response.apparent_encoding:
            response.encoding = response.apparent_encoding

        return {
            "url": url,
            "final_url": response.url,
            "http_status": response.status_code,
            "raw_content": response.text,
            "error": None,
        }

    except requests.RequestException as error:
        return {
            "url": url,
            "final_url": None,
            "http_status": None,
            "raw_content": None,
            "error": str(error),
        }


def fetch_twogis_page(
    params: dict,
    *,
    api_key: str,
    timeout: int,
    allow_redirects: bool = True,
) -> tuple[int, str]:
    """Запросить одну страницу. Возвращаем статус и текст без ключа API."""
    response = requests.get(
        TWOGIS_ITEMS_URL,
        params={**params, "key": api_key},
        timeout=timeout,
        allow_redirects=allow_redirects,
    )
    # response.url содержит ключ, поэтому его нельзя передавать в хранилище.
    return response.status_code, response.text.replace(api_key, "[REDACTED]")


def twogis_query(company_name: str, city: str) -> tuple[str, str]:
    """Поисковая строка и её прежний идентификатор в data/raw."""
    query = " ".join(f"{company_name or ''} {city or ''}".split())
    return query, f"2gis://search?q={query}"


def fetch_twogis_cards(
    company_id: str,
    company_name: str,
    city: str = "",
    fallback_domain: str = "",
    api_key: str | None = None,
    timeout: int = 15,
) -> tuple[list[dict], dict | None]:
    """Вернуть карточки и исходный ответ. Для кэша второй элемент равен None."""
    # twogis.py импортирует эту функцию для старых скриптов.
    # Загружаем парсер при вызове, чтобы избежать циклического импорта.
    from src.collector.twogis import build_twogis_cards

    key = (api_key or os.getenv("TWOGIS_API_KEY") or "").strip()
    if not key:
        return [], None

    query, cache_url = twogis_query(company_name, city)

    if is_url_saved(company_id, cache_url, "2gis"):
        path = _raw_file_path(company_id, cache_url, "2gis")
        cached = json.loads(path.read_text(encoding="utf-8"))
        payload = cached.get("json_data")
        if isinstance(payload, dict):
            return build_twogis_cards(payload, company_name, city, fallback_domain), None

    status, text = fetch_twogis_page(
        {"q": query, "fields": TWOGIS_FIELDS, "page_size": 5},
        api_key=key,
        timeout=timeout,
    )
    raw = {
        "url": cache_url,
        "final_url": TWOGIS_ITEMS_URL,
        "http_status": status,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "raw_content": text,
        "json_data": None,
        "error": None,
    }

    if status >= 400:
        raw["error"] = f"HTTP error: {status}"
        return [], raw

    try:
        payload = json.loads(text)
    except ValueError as err:
        raw["error"] = f"JSON decode error: {err}"
        return [], raw

    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raw["error"] = "Ответ 2ГИС не содержит список result.items"
        return [], raw

    raw["json_data"] = payload
    return build_twogis_cards(payload, company_name, city, fallback_domain), raw
