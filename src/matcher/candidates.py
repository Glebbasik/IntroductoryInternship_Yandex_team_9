"""Отбор кандидатов для классификации. Причины отбора не являются метками."""

import logging
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from itertools import combinations, product
from math import comb
from typing import NotRequired, TypedDict

from src.normalizer import NormalizedCard
from src.normalizer.domain import is_catalog_domain
from src.normalizer.fields import normalize_address

logger = logging.getLogger(__name__)

type CardId = int | str


class PreparedCard(NormalizedCard):
    card_id: CardId
    source: NotRequired[str | None]
    services: NotRequired[str | list[str] | None]
    url: NotRequired[str]


class CandidatePair(TypedDict):
    left_id: CardId
    right_id: CardId
    reasons: list[str]


# Порядок в ответе не зависит от порядка карточек или обхода множеств.
RULES = ("same_domain", "similar_name_city", "same_street_house")
_COMMON = frozenset(
    "фитнес фитнеса фитнесу клуб клуба клубы клубов сеть спортивный спортивная "
    "спорт центр студия тренажерный зал fitness fit club sport gym спб санкт петербург "
    "санктпетербург петербурге москва москве россии районе сайт официальный главная "
    "премиум класса бассейном месяц руб".split()
)
_HOUSE = re.compile(r"(\d+(?:[-/]\d+)*[а-яёa-z]?)(?=\s|$)")


def _variants(value: str | None) -> set[str]:
    return {part.strip().casefold() for part in (value or "").split("|") if part.strip()}


def _name_keys(name: str) -> set[str]:
    # До запятой обычно стоит бренд, после неё — категория из каталога.
    words = re.findall(r"[^\W_]+", name.partition(",")[0])
    keys = {
        word for word in words
        if len(word) >= 3 and word not in _COMMON and not word.isdigit()
    }
    # «Star Fitness» и «StarFitness». В заголовке сайта вокруг бренда бывают
    # другие слова, например «фитнес-клубы A-Fitness».
    for first, second in zip(words, words[1:]):
        if second in {"fit", "fitness", "фитнес"} and first not in _COMMON:
            keys.add(first + second)
    compact = "".join(words)
    if len(compact) >= 3 and not compact.isdigit() and any(w not in _COMMON for w in words):
        keys.add(compact)
    return keys


def _keys(card: PreparedCard) -> Iterator[tuple[str, ...]]:
    norm = card["norm"]
    for domain in _variants(norm.get("own_domain")):
        if not is_catalog_domain(domain):
            yield ("same_domain", domain)

    cities = _variants(norm.get("city"))
    for name in _variants(norm.get("name")):
        for key in _name_keys(name):
            for city in cities:
                yield ("similar_name_city", city, key)

    for address in _variants(norm.get("address")):
        # Нормализатор выдаёт «[город, ]улица, дом [корпус ...]».
        # Уточнения остаются в карточке и доступны модели.
        if "," not in address:
            address = normalize_address(address, [])
        street, _, number = address.rpartition(",")
        street = street.rsplit(",", 1)[-1].strip()
        match = _HOUSE.match(number.strip())
        if street and match:
            yield ("same_street_house", street, match.group(1))


def build_pairs(
    cards: Iterable[PreparedCard], *, touching: set[CardId] | None = None,
) -> list[CandidatePair]:
    """При заданном touching перечислять только пары с хотя бы одним ID из набора."""
    if touching is not None and not touching:
        return []
    groups = defaultdict(set)
    by_id = {}
    for card in cards:
        card_id = card["card_id"]
        if card_id in by_id:
            if card != by_id[card_id]:
                raise ValueError(f"Разные карточки с одним card_id: {card_id}")
            continue
        by_id[card_id] = card
        for key in _keys(card):
            groups[key].add(card_id)

    reasons = defaultdict(set)
    for (rule, *_), group in groups.items():
        active = group if touching is None else group & touching
        if not active:
            continue
        for pair in combinations(sorted(active), 2):
            reasons[pair].add(rule)
        if touching is not None:
            for a, b in product(active, group - active):
                reasons[min(a, b), max(a, b)].add(rule)

    total = comb(len(by_id), 2)
    logger.info(
        "Карточек=%d, возможных пар=%d, кандидатов=%d, доля=%.2f%%",
        len(by_id), total, len(reasons), 100 * len(reasons) / total if total else 0,
    )
    return [
        CandidatePair(
            left_id=left,
            right_id=right,
            reasons=[rule for rule in RULES if rule in matched],
        )
        for (left, right), matched in sorted(reasons.items())
    ]
