"""Добавление подготовленных карточек без повторной классификации старых пар."""

from collections.abc import Callable, Iterable
from copy import deepcopy
from time import perf_counter

from src.graph import build_graph
from src.matcher.candidates import CandidatePair, CardId, PreparedCard, build_pairs

type Resolver = Callable[[list[PreparedCard], list[CandidatePair]], Iterable[dict]]


def pair_id(row: dict) -> tuple[CardId, CardId]:
    a, b = row["left_id"], row["right_id"]
    return (a, b) if a < b else (b, a)


def _by_id(cards: Iterable[PreparedCard]) -> dict[CardId, PreparedCard]:
    result = {}
    for card in cards:
        key = card["card_id"]
        if key in result and result[key] != card:
            raise ValueError(f"Две разные версии карточки в одной порции: {key}")
        result[key] = card
    return result


def _failed(row: dict) -> bool:
    if row.get("error") or not row.get("label"):
        return True
    # classify_pairs передаёт техническую ошибку в тексте объяснения.
    reason = row.get("reason") or ""
    return row["label"] == "uncertain" and reason.startswith("Техническая ошибка:")


def _reuse_decisions(previous, retained):
    answers = {}
    invalidated = set()
    for row in previous["decisions"]:
        key = pair_id(row)
        if key in answers or key in invalidated:
            raise ValueError(f"Повтор решения в состоянии: {key}")
        if key in retained and not _failed(row):
            answers[key] = row
        else:
            invalidated.add(key)
    return answers, invalidated


def _resolve_pending(cards, pending, resolve: Resolver) -> dict:
    if not pending:
        return {}

    missing = {pair_id(pair) for pair in pending}
    answers = {}
    for row in resolve(cards, pending):
        key = pair_id(row)
        if key not in missing:
            raise ValueError(f"Лишнее или повторное решение: {key}")
        if _failed(row):
            error = row.get("error") or row.get("reason") or "нет метки"
            raise ValueError(f"Нет успешного решения для {key}: {error}")
        answers[key] = row
        missing.remove(key)

    if missing:
        raise ValueError(f"Нет решений для {len(missing)} пар, например {min(missing)}")
    return answers


def update_state(
    previous: dict | None, batch: Iterable[PreparedCard], resolve: Resolver,
) -> tuple[dict, dict]:
    """Добавить порцию по card_id или выполнить полный расчёт при previous=None.

    resolve получает все актуальные карточки и только пары без готового решения.
    """
    start = perf_counter()
    if previous is None:
        previous = {"cards": [], "pairs": [], "decisions": []}

    old = _by_id(previous["cards"])
    # Изменение исходных словарей после вызова не должно менять снимок.
    incoming = deepcopy(_by_id(batch))
    added = incoming.keys() - old.keys()
    changed = {key for key, card in incoming.items() if key in old and card != old[key]}
    combined = old | incoming
    cards = [combined[key] for key in sorted(combined)]

    # После правки карточки пара может исчезнуть или сменить причины отбора.
    pairs = {}
    seen = set()
    for pair in previous["pairs"]:
        key = pair_id(pair)
        if key in seen or key[0] == key[1] or any(uid not in old for uid in key):
            raise ValueError(f"Некорректная или повторная пара в состоянии: {key}")
        seen.add(key)
        if changed.isdisjoint(key):
            pairs[key] = pair
    if any(pair_id(row) not in seen for row in previous["decisions"]):
        raise ValueError("Решение вне списка кандидатов в состоянии")
    answers, invalidated = _reuse_decisions(previous, pairs)
    reused = len(answers)

    affected = added | changed if old else None
    candidates = build_pairs(cards, touching=affected)
    pairs.update((pair_id(pair), pair) for pair in candidates)
    keys = sorted(pairs)
    pending = [pairs[key] for key in keys if key not in answers]
    selection_end = perf_counter()

    answers.update(_resolve_pending(cards, pending, resolve))
    decisions = [answers[key] for key in keys]

    # Новый запрет может отменить даже старое объединение.
    graph_start = perf_counter()
    graph = build_graph(cards, decisions)
    graph_end = perf_counter()
    accepted = graph.links["same_branch"]
    forbidden = graph.links["different_branch"] + graph.links["different_company"]
    state = {
        "cards": cards,
        "pairs": [pairs[key] for key in keys],
        "decisions": decisions,
        "components": graph.components,
        "accepted": accepted,
        "forbidden": forbidden,
        "graph_review": graph.review,
    }
    new_old = new_new = 0
    for pair in candidates:
        left_new = pair["left_id"] in added
        right_new = pair["right_id"] in added
        if left_new and right_new:
            new_new += 1
        elif left_new or right_new:
            new_old += 1

    stats = {
        "cards": len(cards),
        "added_cards": len(added),
        "changed_ids": sorted(changed),
        "pairs": len(pairs),
        "new_old": new_old,
        "new_new": new_new,
        "invalidated_pairs": sorted(invalidated),
        "reused_decisions": reused,
        "new_decisions": len(pending),
        "components": len(graph.components),
        "accepted": len(accepted),
        "forbidden": len(forbidden),
        "graph_review": len(graph.review),
        "selection_ms": round((selection_end - start) * 1000, 3),
        "decisions_ms": round((graph_start - selection_end) * 1000, 3),
        "graph_ms": round((graph_end - graph_start) * 1000, 3),
        "total_ms": round((perf_counter() - start) * 1000, 3),
    }
    return state, stats
