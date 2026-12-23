"""Независимая от модели оценка трёх этапов сопоставления."""

import csv
from pathlib import Path

LABELS = {"duplicate", "different_branch", "different_company", "uncertain"}


def _key(row):
    left, right = row["left_id"], row["right_id"]
    if left == right or left in (None, "") or right in (None, ""):
        raise ValueError(f"Некорректная пара: {left!r}, {right!r}")
    # Порядок карточек не важен.
    return frozenset((left, right))


def _metric(numerator, denominator):
    return {
        "numerator": numerator,
        "denominator": denominator,
        "ratio": numerator / denominator if denominator else None,
        "display": (
            f"{numerator}/{denominator} ({numerator / denominator:.1%})"
            if denominator else "нет данных"
        ),
    }


def _index(rows, name):
    result = {}
    for row in rows:
        key = _key(row)
        if key in result:
            raise ValueError(f"Повтор пары в {name}: {row}")
        result[key] = row
    return result


def load_gold(path: str | Path, card_ids=None):
    """Прочитать ручную разметку и при наличии card_ids проверить ссылки."""
    with open(path, encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        required = {"left_id", "right_id", "expected_label", "reason"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"В gold нужны столбцы: {sorted(required)}")
        rows = list(reader)
    _index(rows, "gold")
    known_ids = set(card_ids) if card_ids is not None else None
    for row in rows:
        if row["expected_label"] not in LABELS or not (row["reason"] or "").strip():
            raise ValueError(f"Некорректная разметка: {row}")
        if known_ids is not None and not _key(row) <= known_ids:
            raise ValueError(f"Карточки нет в подготовленном наборе: {row}")
    return rows


def _component_index(components):
    result = {}
    for number, group in enumerate(components):
        if isinstance(group, (str, bytes, dict)):
            raise ValueError("Компонента должна быть списком ID")
        for card_id in group:
            if card_id in result:
                raise ValueError(f"ID встречается повторно в компонентах: {card_id}")
            result[card_id] = number
    return result


def _entry(row, stage, actual, **details):
    return {
        "left_id": row["left_id"],
        "right_id": row["right_id"],
        "expected": row["expected_label"],
        "actual": actual,
        "stage": stage,
        "reason": row.get("reason", ""),
        **details,
    }


def evaluate(gold, pairs, decisions=None, components=None):
    """Сравнить эталон с результатами этапов.

    gold: записи left_id, right_id, expected_label, reason.
    pairs: записи left_id, right_id (reasons необязателен).
    decisions: записи left_id, right_id, label; label=None — ответа нет.
    components: списки ID всех компонент, включая одиночные карточки.
    None у decisions/components означает, что этап ещё не выполнен.
    Все ID должны относиться к одному подготовленному набору.
    """
    gold = _index(gold, "gold")
    candidates = _index(pairs, "pairs")
    decisions_ready = decisions is not None
    answers = _index(decisions if decisions_ready else [], "decisions")
    for key, row in answers.items():
        if key not in candidates:
            raise ValueError(f"Решение без пары-кандидата: {row}")
        if row["label"] is not None and row["label"] not in LABELS:
            raise ValueError(f"Неизвестная метка: {row['label']!r}")
    groups = _component_index(components) if components is not None else None

    duplicate_total = selected_duplicates = 0
    classified = classified_known = correct = uncertain_answers = 0
    checked_positive = checked_negative = false_merge = missed_duplicate = 0
    errors, ambiguous, unanswered, uncheckable = [], [], [], []

    for key, row in gold.items():
        expected = row["expected_label"]
        if expected not in LABELS:
            raise ValueError(f"Неизвестная эталонная метка: {expected!r}")
        selected = key in candidates
        label = answers[key]["label"] if key in answers else None
        same_group = None
        if groups is not None and key <= groups.keys():
            left, right = row["left_id"], row["right_id"]
            same_group = groups[left] == groups[right]

        if expected == "duplicate":
            duplicate_total += 1
            if selected:
                selected_duplicates += 1
            else:
                errors.append(_entry(row, "candidate_selection", "not_selected"))

        if selected and label is None:
            unanswered.append(_entry(row, "classification", "not_classified"))
        elif selected:
            classified += 1
            uncertain_answers += label == "uncertain"
            if expected != "uncertain":
                classified_known += 1
                if label == expected:
                    correct += 1
                else:
                    errors.append(_entry(row, "classification", label))

        if expected == "uncertain":
            ambiguous.append(_entry(
                row, "ambiguous", label,
                selected=selected, same_component=same_group,
            ))
            continue

        if groups is None:
            continue
        if same_group is None:
            uncheckable.append(_entry(row, "components", "missing_card"))
            continue

        if expected == "duplicate":
            checked_positive += 1
            if not same_group:
                missed_duplicate += 1
                errors.append(_entry(row, "components", "different_components"))
        else:  # distinct branches and distinct companies must not be merged
            checked_negative += 1
            if same_group:
                false_merge += 1
                errors.append(_entry(row, "components", "same_component"))

    return {
        "metrics": {
            "duplicate_candidate_recall": _metric(selected_duplicates, duplicate_total),
            "classification_accuracy": _metric(correct, classified_known),
            "uncertain_answers": _metric(uncertain_answers, classified),
            "false_merges": _metric(false_merge, checked_negative),
            "missed_duplicates": _metric(missed_duplicate, checked_positive),
        },
        "counts": {
            "gold_pairs": len(gold),
            "candidate_pairs": len(candidates),
            "gold_candidates": sum(key in candidates for key in gold),
            "classified_gold_pairs": classified,
            "unanswered_gold_candidates": len(unanswered),
            "ambiguous_gold_pairs": len(ambiguous),
            "uncheckable_component_pairs": len(uncheckable),
        },
        "stages": {
            "classification_available": decisions_ready,
            "components_available": groups is not None,
        },
        "errors": errors,
        "ambiguous": ambiguous,
        "unanswered": unanswered,
        "uncheckable_components": uncheckable,
    }
