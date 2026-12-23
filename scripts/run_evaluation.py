"""Офлайн-проверка решений с URL в качестве идентификаторов карточек."""

import argparse
import csv
import json
from pathlib import Path

from src.analyzer import evaluate, load_gold
from src.analyzer.matcher_output import decision_label


def read_json(path):
    if path is None:
        return None
    if path.suffix == ".jsonl":
        return [
            json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path("data/extracted_websites.csv"))
    parser.add_argument("--gold", type=Path, default=Path("tests/fixtures/gold.csv"))
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--components", type=Path)
    parser.add_argument("--output", type=Path, default=Path("output/analyzer/report.json"))
    args = parser.parse_args()

    from src.matcher.cards import prepare_cards
    from src.matcher.candidates import build_pairs

    with args.csv.open(encoding="utf-8-sig", newline="") as file:
        cards, _ = prepare_cards(csv.DictReader(file))
    gold = load_gold(args.gold, (card["card_id"] for card in cards))
    pairs = build_pairs(cards)
    decisions = read_json(args.decisions)
    for row in decisions or []:
        if row["label"] != "duplicate":
            row["label"] = decision_label(row)
    groups = read_json(args.components)
    if groups is not None:
        groups = [group["card_ids"] if isinstance(group, dict) else group for group in groups]
    report = evaluate(gold, pairs, decisions, groups)
    labels = {
        "duplicate_candidate_recall": "Дубли, прошедшие отбор",
        "classification_accuracy": "Точность классификации (однозначные пары)",
        "uncertain_answers": "Неопределённые ответы модели",
        "false_merges": "Ложные объединения",
        "missed_duplicates": "Пропущенные дубли в компонентах",
    }
    for key, value in report["metrics"].items():
        print(f"{labels[key]}: {value['display']}")
    for key, value in report["counts"].items():
        print(f"{key}: {value}")
    for field in ("errors", "ambiguous", "unanswered", "uncheckable_components"):
        print(f"\n{field}:")
        for row in report[field]:
            print(json.dumps(row, ensure_ascii=False))
        if not report[field]:
            print("нет записей")
    if not report["stages"]["classification_available"]:
        print("\nКлассификация не выполнялась.")
    if not report["stages"]["components_available"]:
        print("Компоненты ещё не переданы.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Отчёт: {args.output}")


if __name__ == "__main__":
    main()
