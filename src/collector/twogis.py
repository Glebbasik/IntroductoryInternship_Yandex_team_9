import json
import logging
import os
from datetime import datetime, timezone

import requests

from src.collector.storage import _raw_file_path, is_url_saved
from src.normalizer.domain import normalize_own_domain

TWOGIS_ITEMS_URL = "https://catalog.api.2gis.ru/3.0/items"
logger = logging.getLogger(__name__)


def _clean_text(value: str) -> str:
    if not value:
        return ""
    return " ".join(str(value).split()).strip()


def _extract_domain_from_contacts(item: dict) -> str:
    for group in item.get("contact_groups") or []:
        if not isinstance(group, dict):
            continue
        for contact in group.get("contacts") or []:
            if not isinstance(contact, dict):
                continue
            if contact.get("type") == "website":
                raw_url = _clean_text(contact.get("url") or contact.get("text") or "")
                if raw_url:
                    host = normalize_own_domain(raw_url)
                    if host:
                        return host
    return ""


def _extract_address_and_city(item: dict, fallback_city: str) -> tuple[str, str]:
    city = _clean_text(fallback_city)
    parts = []

    for div in reversed(item.get("adm_div") or []):
        if not isinstance(div, dict):
            continue
        if div.get("type") in ("city", "settlement") and div.get("name"):
            city = _clean_text(div["name"]) or city
            break

    address_obj = item.get("address") or {}
    if isinstance(address_obj, dict):
        comp_texts = [
            _clean_text(component.get("name", ""))
            for component in (address_obj.get("components") or [])
            if isinstance(component, dict) and component.get("name")
        ]
        parts.extend(comp_texts)
        comment = _clean_text(address_obj.get("comment", ""))
        if comment:
            parts.append(comment)

    if not parts and item.get("address_name"):
        parts.append(_clean_text(item["address_name"]))

    unique_parts = []
    for p in parts:
        if p and p not in unique_parts:
            unique_parts.append(p)

    return ", ".join(unique_parts), city


def _extract_schedule(item: dict) -> str:
    schedule = item.get("schedule") or {}
    if not isinstance(schedule, dict):
        return ""

    days_order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    ru_days = {
        "Mon": "Пн",
        "Tue": "Вт",
        "Wed": "Ср",
        "Thu": "Чт",
        "Fri": "Пт",
        "Sat": "Сб",
        "Sun": "Вс",
    }

    lines = []
    for day in days_order:
        day_info = schedule.get(day)
        if isinstance(day_info, dict):
            intervals = [
                f"{_clean_text(hours.get('from', ''))}-{_clean_text(hours.get('to', ''))}".strip("-")
                for hours in (day_info.get("working_hours") or [])
                if isinstance(hours, dict) and (hours.get("from") or hours.get("to"))
            ]
            if intervals:
                lines.append(f"{ru_days[day]}: {', '.join(intervals)}")

    return "; ".join(lines)


def _extract_services(item: dict) -> str:
    rubrics = []
    for r in item.get("rubrics") or []:
        if isinstance(r, dict) and r.get("name"):
            lbl = _clean_text(r["name"])
            if lbl and lbl not in rubrics:
                rubrics.append(lbl)
    return " | ".join(rubrics)


def build_twogis_cards(
    payload: dict,
    company_name: str,
    fallback_city: str = "",
    fallback_domain: str = "",
    source: str = "2gis",
    max_cards: int | None = 5,
) -> list[dict]:
    """Return one record per valid source card in a 2GIS response."""
    collected_date = datetime.now(timezone.utc).strftime("%d.%m.%y")
    result = payload.get("result") if isinstance(payload, dict) else None
    items = result.get("items", []) if isinstance(result, dict) else []
    if not isinstance(items, list):
        items = []
    clean_fallback_domain = normalize_own_domain(_clean_text(fallback_domain)) or ""

    if not items:
        logger.warning("В ответе 2ГИС нет элементов каталога")
        return []

    cards = []
    for item in items:
        if not isinstance(item, dict):
            continue

        addr, city = _extract_address_and_city(item, fallback_city)
        domain = _extract_domain_from_contacts(item) or clean_fallback_domain
        item_id = _clean_text(item.get("id", ""))
        card_url = f"https://2gis.ru/firm/{item_id}" if item_id else ""
        card_name = _clean_text(item.get("name", "")) or _clean_text(company_name)
        if not item_id:
            logger.warning("Пропуск карточки 2ГИС без id: невозможно сформировать прямой URL")
            continue
        if not card_name:
            logger.warning("Пропуск карточки 2ГИС без названия")
            continue

        cards.append(
            {
                "название": card_name,
                "собственный домен": domain,
                "адрес точки": addr,
                "город": city,
                "график": _extract_schedule(item),
                "услуги": _extract_services(item),
                "URL": card_url,
                "дата": collected_date,
                "источник": source,
            }
        )
        if max_cards is not None and len(cards) >= max_cards:
            break

    if not cards:
        logger.warning("В ответе 2ГИС не найдено валидных карточек с id для URL")
    return cards


def fetch_twogis_cards(
    company_id: str,
    company_name: str,
    city: str = "",
    fallback_domain: str = "",
    api_key: str | None = None,
    timeout: int = 15,
) -> tuple[list[dict], dict | None]:
    source = "2gis"
    key = (api_key or os.getenv("TWOGIS_API_KEY") or "").strip()
    query_text = " ".join(part for part in [_clean_text(company_name), _clean_text(city)] if part).strip()
    cache_key_url = f"2gis://search?q={query_text}"

    if not key:
        return (
            build_twogis_cards({}, company_name=company_name, fallback_city=city, fallback_domain=fallback_domain, source=source),
            None,
        )

    if is_url_saved(company_id, cache_key_url, source=source):
        raw_path = _raw_file_path(company_id, cache_key_url, source=source)
        if raw_path.exists():
            with open(raw_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            payload = cached.get("json_data")
            if isinstance(payload, dict):
                return (
                    build_twogis_cards(payload, company_name=company_name, fallback_city=city, fallback_domain=fallback_domain, source=source),
                    None,
                )

    params = {
        "q": query_text,
        "key": key,
        "fields": "items.address,items.adm_div,items.schedule,items.rubrics,items.contact_groups",
        "page_size": 5,
    }

    resp = requests.get(TWOGIS_ITEMS_URL, params=params, timeout=timeout)
    status = resp.status_code

    raw_entry = {
        "url": cache_key_url,
        "final_url": TWOGIS_ITEMS_URL,  # resp.url содержит ключ API.
        "http_status": status,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "raw_content": resp.text.replace(key, "[REDACTED]"),
        "json_data": None,
        "error": None if resp.ok else f"HTTP error: {status}",
    }

    if resp.ok:
        try:
            payload = json.loads(raw_entry["raw_content"])
            result = payload.get("result") if isinstance(payload, dict) else None
            if not isinstance(result, dict) or not isinstance(result.get("items"), list):
                raw_entry["error"] = "Ответ 2ГИС не содержит список result.items"
                return [], raw_entry
            raw_entry["json_data"] = payload
            cards = build_twogis_cards(
                payload,
                company_name=company_name,
                fallback_city=city,
                fallback_domain=fallback_domain,
                source=source,
            )
            return cards, raw_entry
        except ValueError as err:
            raw_entry["error"] = f"JSON decode error: {err}"

    fallback_cards = build_twogis_cards(
        {},
        company_name=company_name,
        fallback_city=city,
        fallback_domain=fallback_domain,
        source=source,
    )
    return fallback_cards, raw_entry
