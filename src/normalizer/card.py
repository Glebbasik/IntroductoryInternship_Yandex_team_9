from collections.abc import Callable, Mapping
from typing import TypedDict

from .domain import normalize_own_domain
from .fields import SPB, is_other_city_address, normalize_address, normalize_city, normalize_name


class CardFields(TypedDict):
    name: str | None
    own_domain: str | None
    city: str | None
    address: str | None


class NormalizedCard(TypedDict):
    raw: CardFields
    norm: CardFields
    flags: list[str]


def _variants(value: str | None, normalize: Callable[[str], str | None]) -> list[str]:
    parts = (part.strip() for part in (value or "").split("|"))
    normalized = (normalize(part) for part in parts if part)
    return list(dict.fromkeys(item for item in normalized if item))


def normalize_card(card: Mapping[str, str | None] | NormalizedCard) -> NormalizedCard | None:
    """Возвращает None для иногородней карточки. Пустой город оставляет неизвестным."""
    source = card["raw"] if isinstance(card.get("raw"), Mapping) else card
    raw = CardFields(
        name=source.get("name", source.get("название")),
        own_domain=source.get("own_domain", source.get("собственный домен")),
        city=source.get("city", source.get("город")),
        address=source.get("address", source.get("адрес точки")),
    )
    cities = _variants(raw["city"], normalize_city)
    if cities and SPB not in cities:
        return None

    # На сайте сети могут одновременно встречаться адреса нескольких городов.
    variants = _variants(raw["address"], str.strip)
    addresses = list(dict.fromkeys(
        normalize_address(value, [SPB])
        for value in variants if not is_other_city_address(value, cities)
    ))
    if variants and not addresses:
        return None
    norm = CardFields(
        name=" | ".join(_variants(raw["name"], normalize_name)) or None,
        own_domain=" | ".join(_variants(raw["own_domain"], normalize_own_domain)) or None,
        city=SPB if cities else None,
        address=" | ".join(addresses) or None,
    )
    flags = []
    if not addresses:
        flags.append("missing_address")
    elif len(addresses) > 1:
        flags.append("multiple_addresses")
    return NormalizedCard(raw=raw, norm=norm, flags=flags)
