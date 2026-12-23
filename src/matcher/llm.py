"""Поток решений для общего скрипта сопоставления."""

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import TypedDict

from .candidates import CandidatePair, CardId, PreparedCard
from .model import ModelConfig, ModelError, ModelRequest, classify_pair


class Decision(TypedDict):
    left_id: CardId
    right_id: CardId
    label: str
    reason: str


def decide(request: ModelRequest, config: ModelConfig) -> tuple[Decision, str | None]:
    """Один сбой не прерывает поток. Отдельный признак нужен для кэша и оценки."""
    left, right = request["left_id"], request["right_id"]
    try:
        answer = classify_pair(request, config=config)
    except ModelError as exc:
        reason = f"Техническая ошибка: {exc}"
        return Decision(left_id=left, right_id=right, label="uncertain", reason=reason), str(exc)
    return Decision(left_id=left, right_id=right, **answer), None


def _address_conflict(request: ModelRequest, label: str) -> str | None:
    if label not in ("same_branch", "different_branch"):
        return None
    locations = []
    for card in (request["left"], request["right"]):
        address = card["norm"].get("address") or ""
        flags = card.get("flags", [])
        if "missing_address" in flags or not address.strip():
            return "У одной из карточек нет адреса для сравнения филиалов."
        if "multiple_addresses" in flags or "|" in address:
            return "У карточки несколько адресов без однозначной привязки к одному филиалу."
        # Нормализованный адрес имеет вид «[город, ]улица, дом [уточнения]».
        prefix, _, number = address.rpartition(",")
        street = prefix.rsplit(",", 1)[-1].strip().casefold().replace("ё", "е")
        house = re.match(r"\d+", number.strip())
        if street and house:
            locations.append((street, house.group()))
    if label == "same_branch" and len(locations) == 2:
        (street_a, house_a), (street_b, house_b) = locations
        if street_a != street_b and house_a != house_b:
            return "Модель указала одну точку, но в карточках различаются и улицы, и номера домов."
    return None


def check_addresses(request: ModelRequest, decision: Decision) -> Decision:
    """Перед объединением исключить явные противоречия в адресах."""
    reason = _address_conflict(request, decision["label"])
    if reason:
        return Decision(
            left_id=decision["left_id"], right_id=decision["right_id"],
            label="uncertain", reason=reason,
        )
    return decision


def classify_pairs(
    cards: Iterable[PreparedCard] | Mapping[CardId, PreparedCard],
    pairs: Iterable[CandidatePair],
    *,
    config: ModelConfig | None = None,
) -> Iterator[Decision]:
    """Сохранить порядок, повторы и ID входных пар. Запрос выполняется при итерации."""
    config = config or ModelConfig.from_env()
    if isinstance(cards, Mapping):
        by_id = cards
    else:
        by_id = {}
        for card in cards:
            key = card["card_id"]
            if key in by_id:
                raise ValueError(f"Повторный card_id: {key}")
            by_id[key] = card
    for pair in pairs:
        a, b = pair["left_id"], pair["right_id"]
        if a not in by_id or b not in by_id:
            yield Decision(
                left_id=a, right_id=b, label="uncertain",
                reason="Техническая ошибка: карточка отсутствует во входных данных",
            )
            continue
        request = ModelRequest(
            left_id=a, right_id=b, reasons=pair.get("reasons", []), left=by_id[a], right=by_id[b],
        )
        decision, _ = decide(request, config)
        yield check_addresses(request, decision)
