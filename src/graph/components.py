"""Построение компонент с учётом явных запретов на объединение."""

import re
from collections.abc import Iterable
from typing import NotRequired, TypedDict

import networkx as nx

from src.matcher.candidates import CardId


class Component(TypedDict):
    component_id: CardId
    card_ids: list[CardId]


class ForbiddenPair(TypedDict):
    left_id: CardId
    right_id: CardId
    label: str


class ReviewPair(TypedDict):
    left_id: CardId
    right_id: CardId
    reason: str
    blocked_by: NotRequired[ForbiddenPair]


def _conflict(bans: nx.Graph, first: set[CardId], second: set[CardId]) -> ForbiddenPair | None:
    """Выбрать один воспроизводимый пример запрета между группами."""
    pair = min(
        ((min(a, b), max(a, b)) for a in first for b in bans[a] if b in second),
        default=None,
    )
    if pair is None:
        return None
    a, b = pair
    return ForbiddenPair(left_id=a, right_id=b, label=bans[a][b]["label"])


def _location(card: dict) -> dict[str, str]:
    """Только явные части нормализованного адреса. Пропуск не означает конфликт."""
    address = (card.get("norm", {}).get("address") or "").casefold().replace("ё", "е")
    prefix, _, number = address.rpartition(",")
    street = prefix.rsplit(",", 1)[-1].strip()
    house = re.match(r"(\d+(?:[-/]\d+)*)([а-яa-z]?)(?=\s|$)", number.strip())
    if not street or not house or "|" in address:
        return {}
    parts = {"улица": street, "дом": house[1]}
    if house[2]:
        parts["литера"] = house[2]
    for name, value in re.findall(r"\b(корпус|строение|литера)\s+(\w+)", number):
        parts[name] = value
    return parts


def build_components(
    cards: Iterable[dict], decisions: Iterable[dict]
) -> tuple[list[Component], list[ReviewPair]]:
    """Вернуть группы карточек и спорные пары в стабильном порядке по ID."""
    graph = nx.Graph()
    ambiguous = {}
    locations = {}
    for card in cards:
        node = card["card_id"]
        if node in graph:
            raise ValueError(f"Повторный card_id: {node}")
        graph.add_node(node)
        locations[node] = _location(card)
        for flag in ("multiple_addresses", "missing_address"):
            if flag in card.get("flags", []):
                ambiguous[node] = flag
                break

    bans = nx.Graph()
    bans.add_nodes_from(graph)
    proposals = set()
    pending = set()
    for decision in decisions:
        a, b = sorted((decision["left_id"], decision["right_id"]))
        if a not in graph or b not in graph or a == b:
            raise ValueError(f"Некорректная пара карточек: {a}, {b}")
        label = decision["label"]
        if decision.get("error") or label is None:
            pending.add((a, b, "model_error"))
        elif label in ("different_branch", "different_company"):
            # Если модель дала два разных запрета, сохраняем один в стабильном порядке.
            if not bans.has_edge(a, b) or label < bans[a][b]["label"]:
                bans.add_edge(a, b, label=label)
        elif label in ("same_branch", "same_location", "duplicate"):
            proposals.add((a, b))
        elif label in ("uncertain", "unclear"):
            pending.add((a, b, "uncertain"))
        else:
            raise ValueError(f"Неизвестная метка для пары {a}, {b}: {label!r}")

    review = [ReviewPair(left_id=a, right_id=b, reason=reason) for a, b, reason in pending]
    # Участники одной компоненты ссылаются на одно множество. При слиянии
    # обновляем только меньшую группу, чтобы не обходить всю цепочку заново.
    group_for = {node: {node} for node in graph}
    for a, b in sorted(proposals):
        if a in ambiguous or b in ambiguous:
            review.append(ReviewPair(left_id=a, right_id=b, reason=ambiguous.get(a) or ambiguous[b]))
            continue
        first, second = group_for[a], group_for[b]
        if first is second:
            continue
        left, right = locations[a], locations[b]
        if len(first) > len(second):
            first, second = second, first
            left, right = right, left
        conflict = _conflict(bans, first, second)
        if conflict:
            review.append(ReviewPair(
                left_id=a, right_id=b, reason="forbidden_pair", blocked_by=conflict,
            ))
            continue
        # Сверяем всю группу, чтобы карточка без корпуса не связала корпуса 1 и 2.
        if any(left[key] != right[key] for key in left.keys() & right.keys()):
            review.append(ReviewPair(left_id=a, right_id=b, reason="address_conflict"))
            continue
        graph.add_edge(a, b)
        right.update(left)
        second.update(first)
        for node in first:
            group_for[node] = second
            locations[node] = right

    components = [
        Component(component_id=min(group), card_ids=sorted(group))
        for group in nx.connected_components(graph)
    ]
    components.sort(key=lambda group: group["component_id"])
    review.sort(key=lambda item: (item["left_id"], item["right_id"], item["reason"]))
    return components, review
