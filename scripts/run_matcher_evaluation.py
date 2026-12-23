"""Evaluate current matcher outputs; optionally classify only gold candidates."""

import argparse
import json
from pathlib import Path

from src.analyzer.matcher_output import evaluate_matcher, select_gold_requests
from scripts.run_evaluation import read_json


def print_metrics(metrics):
    titles = {
        "duplicate_candidate_recall": "Дубли, прошедшие отбор",
        "classification_accuracy": "Точность классификации (однозначные пары)",
        "uncertain_answers": "Неопределённые ответы модели",
        "false_merges": "Ложные объединения",
        "missed_duplicates": "Пропущенные дубли в компонентах",
    }
    for key, value in metrics.items():
        print(f"{titles[key]}: {value['display']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path("data/extracted_websites.csv"))
    parser.add_argument("--gold", type=Path, default=Path("tests/fixtures/gold.csv"))
    parser.add_argument(
        "--candidates", type=Path, default=Path("output/candidates/candidates.jsonl")
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--predictions", type=Path)
    mode.add_argument("--classify-gold", action="store_true")
    parser.add_argument("--components", type=Path)
    parser.add_argument("--output", type=Path, default=Path("output/analyzer/matcher_report.json"))
    args = parser.parse_args()

    from scripts.run_candidates import CONTROL_PAIRS, load_cards
    from src.matcher.candidates import build_pairs

    cards = load_cards(args.csv)
    requests = read_json(args.candidates)
    # Не допускаем оценку по sample.jsonl или по устаревшему/неполному отбору.
    expected = {
        frozenset((row["left_id"], row["right_id"])): set(row["reasons"])
        for row in build_pairs(cards)
    }
    actual = {
        frozenset((row["left_id"], row["right_id"])): set(row["reasons"])
        for row in requests
    }
    if expected != actual or len(actual) != len(requests):
        raise ValueError("candidates.jsonl не соответствует полному текущему отбору")

    preflight = evaluate_matcher(args.gold, cards, requests)
    predictions_path = args.predictions
    if args.classify_gold:
        from src.matcher.batch import classify_file
        from src.matcher.model import ModelConfig, ModelError

        selected = select_gold_requests(args.gold, requests)
        target_dir = args.candidates.parent
        source = target_dir / "gold_requests.jsonl"
        predictions_path = target_dir / "gold_predictions.jsonl"
        source.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in selected),
            encoding="utf-8",
        )
        print(f"Классификация {len(selected)} эталонных кандидатов.")
        try:
            classify_file(source, predictions_path, ModelConfig.from_env())
        except ModelError as error:
            print(f"Классификация завершилась не полностью: {error}")
            # Сохраняем неполный отчёт, а не превращаем отсутствие
            # результата в метку unclear.
            if not predictions_path.exists():
                predictions_path = None

    if predictions_path is None and args.components is None:
        report = evaluate_matcher(
            args.gold, cards, requests, prompt_controls=CONTROL_PAIRS.values()
        )
    else:
        report = evaluate_matcher(
            args.gold, cards, requests, read_json(predictions_path),
            read_json(args.components), prompt_controls=CONTROL_PAIRS.values(),
        )
    assert preflight["counts"]["gold_candidates"] == report["counts"]["gold_candidates"]

    print("\nВсе эталонные пары:")
    print_metrics(report["metrics"])
    for key, value in report["counts"].items():
        print(f"{key}: {value}")
    separate = report["without_prompt_controls"]
    print(f"\nБез {separate['excluded_gold_pairs']} пар, на которых настраивался промпт:")
    print_metrics(separate["metrics"])
    for field in ("errors", "ambiguous", "unanswered", "uncheckable_components"):
        print(f"\n{field}:")
        for record in report[field]:
            print(json.dumps(record, ensure_ascii=False))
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
