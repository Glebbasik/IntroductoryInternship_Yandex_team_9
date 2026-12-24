import json

from bs4 import BeautifulSoup

from src.normalizer.domain import normalize_own_domain


def build_yandex_cards(html: str) -> list[dict]:
    tag = BeautifulSoup(html, "lxml").select_one("script.state-view")

    if not tag:
        return []

    try:
        state = json.loads(tag.get_text())
    except ValueError:
        return []

    cards = {}

    for block in state.get("stack", []):
        for item in (block.get("results") or {}).get("items", []):

            # Оставляем только организации
            if item.get("type") != "business":
                continue

            # Проверяем категорию организации
            categories = item.get("categories") or []

            if not any(c.get("class") == "fitness" for c in categories):
                continue

            # Извлекаем адрес
            addr = item.get("compositeAddress") or {}

            # Пока работаем только с Санкт-Петербургом
            if addr.get("locality") not in {
                "Санкт-Петербург",
                "Saint Petersburg",
            }:
                continue

            oid = str(item.get("id", ""))
            name = item.get("title")
            street = addr.get("street")
            house = addr.get("house")

            # Пропускаем неполные карточки
            if not (oid.isdigit() and name and street and house):
                continue

            sites = item.get("urls") or []

            cards[oid] = {
                "название": name,
                "город": "Санкт-Петербург",
                "адрес точки": f"{street}, {house}",
                "собственный домен": (
                    normalize_own_domain(sites[0])
                    if sites else None
                ),
                "график": item.get("workingTimeText") or "",
                "услуги": " | ".join(
                    c["name"] for c in categories if c.get("name")
                ),
                "URL": f"https://yandex.ru/maps/org/{oid}/",
                "источник": "yandex_maps",
            }

    return list(cards.values())