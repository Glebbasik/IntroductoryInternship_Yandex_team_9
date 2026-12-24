"""Дополнение из OpenStreetMap. Только фитнес-центры внутри границы Санкт-Петербурга."""

from datetime import datetime
from hashlib import sha256
from pathlib import Path

from src.dataset.snapshots import read_json, validate_cards, write_json
from src.normalizer import normalize_card
from src.normalizer.fields import SPB, normalize_city

QUERY = ('[out:json][timeout:50];area["boundary"="administrative"]["ISO3166-2"="RU-SPE"]->.spb;'
         'nwr(area.spb)["leisure"="fitness_centre"]["name"];out tags;')
ENDPOINT = "https://overpass-api.de/api/interpreter"
TAGS = ("name", "leisure", "addr:city", "addr:street", "addr:housenumber",
        "opening_hours", "sport", "website", "contact:website")


def freeze_osm(raw_path: Path, target: Path, captured: str):
    """Сохранить только нужные для сравнения теги ответа на QUERY."""
    data = read_json(raw_path)
    if data.get("remark") or not data["elements"]:
        raise ValueError("Неполный ответ Overpass")
    entries = []
    for element in data["elements"]:
        tags = element["tags"]
        city = tags.get("addr:city")
        if city and normalize_city(city) != SPB:
            continue
        entries.append({"type": element["type"], "id": element["id"],
                        "tags": {k: tags[k] for k in TAGS if k in tags}})
    subset = {
        "attribution": "© OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright",
        "endpoint": ENDPOINT, "query": QUERY, "collected_at": captured,
        "osm_base": data["osm3s"]["timestamp_osm_base"],
        "raw_sha256": sha256(raw_path.read_bytes()).hexdigest(),
        "returned": len(data["elements"]), "excluded_city": len(data["elements"]) - len(entries),
        "elements": entries,
    }
    osm_cards(subset)
    write_json(target, subset)


def osm_cards(data):
    """При отсутствии addr:city город задан геофильтром запроса RU-SPE."""
    if data["query"] != QUERY or data["returned"] != len(data["elements"]) + data["excluded_city"]:
        raise ValueError("Не совпадают границы или размер выгрузки")
    datetime.fromisoformat(data["collected_at"])
    cards = []
    for element in data["elements"]:
        tags = element["tags"]
        if (element["type"] not in {"node", "way", "relation"} or not str(element["id"]).isdigit()
                or tags["leisure"] != "fitness_centre" or not tags["name"].strip()):
            raise ValueError("Некорректный объект OpenStreetMap")
        city = tags.get("addr:city") or "Санкт-Петербург"
        if normalize_city(city) != SPB:
            raise ValueError("Объект вне Санкт-Петербурга")
        url = f'https://www.openstreetmap.org/{element["type"]}/{element["id"]}'
        street, house = tags.get("addr:street"), tags.get("addr:housenumber")
        raw = {
            "url": url, "source": "openstreetmap", "name": tags["name"],
            "city": city, "address": f"{street}, {house}" if street and house else None,
            "own_domain": tags.get("website") or tags.get("contact:website"),
            "services": tags.get("sport"), "schedule": tags.get("opening_hours"),
            "scraped_at": data["collected_at"],
        }
        prepared = normalize_card(raw)
        if prepared is None:
            raise ValueError(f"Город противоречит адресу: {url}")
        cards.append({**prepared, "raw": raw, "url": url, "card_id": url, "source": raw["source"]})
    return validate_cards(cards)
