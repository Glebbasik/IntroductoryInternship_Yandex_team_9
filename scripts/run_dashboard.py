"""Собрать автономный HTML из сводки или снимка общего пайплайна."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.dashboard.builder import write_dashboard


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def example_snapshot(example):
    """Пересчитать локальные решения, сохранив исходный прогон только для сравнения."""
    from scripts.run_matching import (
        DEFAULT_CSV, DEFAULT_GOLD, build_review, decode_jsonl, make_requests,
        pair_key, prepare_input, validate_decisions,
    )
    from src.analyzer import load_gold
    from src.analyzer.matcher_output import evaluate_matcher
    from src.dashboard.builder import build_snapshot
    from src.graph import build_graph
    from src.matcher.candidates import build_pairs
    from src.matcher.local import classify_local, graph_cards

    with TemporaryDirectory() as folder:
        if example == "spb":
            from final_dashboards.spb_1007.rebuild import load_run

            cards, pairs, requests, previous, gold_path = load_run(Path(folder))
        else:
            cards, _ = prepare_input(DEFAULT_CSV)
            pairs = build_pairs(cards)
            requests = make_requests(cards, pairs)
            raw = decode_jsonl(Path("data/processed/decisions.jsonl").read_bytes())
            previous = validate_decisions(raw, cards, pairs)
            gold_path = DEFAULT_GOLD
        gold = load_gold(gold_path)
        rows = validate_decisions(classify_local(cards, pairs), cards, pairs)
        graph = build_graph(graph_cards(cards), rows)
        evaluation = evaluate_matcher(gold_path, cards, requests, rows, graph.components)

    review, missing = build_review(cards, pairs, rows, graph.review, gold)
    snapshot = build_snapshot(cards, pairs, rows, graph.components, review, missing, evaluation, mode="local")
    snapshot["details"]["graph_links"] = graph.links
    summary = snapshot["summary"]
    summary.update(city="Санкт-Петербург", gold_total=len(load_gold(DEFAULT_GOLD)),
                   gold_by_label=dict(Counter(row["expected_label"] for row in gold)),
                   method="Локальные правила по названию, услугам, адресу и домену")
    baseline = {pair_key(row): row for row in previous}
    if baseline.keys() != {pair_key(row) for row in rows}:
        raise ValueError("Пары исходного и локального прогона расходятся")
    queue = set()
    if example == "spb":
        # Присланный review.csv совпадает с очередью matcher_review по всем ID.
        initial = build_graph(cards, previous)
        original_review, _ = build_review(cards, pairs, previous, initial.review, gold)
        queue = {pair_key(row) for row in original_review if row["origin"] == "matcher_review"}
        summary["previous_graph_review_pairs"] = len(initial.review)
        summary["review_csv_pairs"] = len(queue)
        summary["review_csv_uncertain"] = sum(
            row["label"] == "uncertain" and pair_key(row) in queue for row in rows
        )
    for row in rows:
        old = baseline[pair_key(row)]
        if example == "spb":
            row["in_review_csv"] = pair_key(row) in queue
        row["previous_decision"] = {"label": old["label"], "reason": old["reason"]}
    summary["previous_uncertain"] = sum(row["label"] == "uncertain" for row in previous)
    summary["resolved_uncertain"] = sum(
        row["previous_decision"]["label"] == "uncertain" and row["label"] != "uncertain" for row in rows
    )
    summary["new_uncertain"] = sum(
        row["previous_decision"]["label"] != "uncertain" and row["label"] == "uncertain" for row in rows
    )
    return snapshot


def publish_example(snapshot, folder):
    """Записать HTML и его сверяемые данные из одного снимка."""
    write_dashboard(snapshot, folder / "report.html")
    write_example_data(snapshot, folder)


def write_example_data(snapshot, folder):
    """Сохранить данные отдельно, не перерисовывая готовый HTML."""
    from src.dashboard.builder import _publish

    for filename, key in (("summary.json", "summary"), ("matcher_report.json", "evaluation")):
        _publish(folder / filename, json.dumps(snapshot[key], ensure_ascii=False, indent=2) + "\n")
    rows = snapshot["details"]["decisions"]
    _publish(folder / "decisions.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    if folder.name in ("spb", "spb_1007"):
        results = "Санкт-Петербург. Локальное сопоставление карточек\n"
        results += json.dumps(snapshot["summary"], ensure_ascii=False, indent=2)
        results += "\nОтчёт: matcher_report.json\n"
        _publish(folder / "results.txt", results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--example", choices=("replay", "spb"), help="Локальный прогон, по умолчанию spb")
    source.add_argument("--summary", type=Path, help="Сводка одного прогона в JSON")
    source.add_argument("--data", type=Path, help="Готовый dashboard_data.json")
    parser.add_argument("--evaluation", type=Path, help="matcher_report.json того же прогона")
    parser.add_argument("--output", type=Path, help="Путь к HTML, по умолчанию report.html рядом с входом")
    args = parser.parse_args(argv)
    if args.data and args.evaluation:
        parser.error("Файл --data уже содержит результаты оценки")
    demo = not args.data and not args.summary
    if demo:
        if args.evaluation:
            parser.error("Укажите --summary для этой оценки")
        args.example = args.example or "spb"

    source_path = args.data or args.summary or Path("examples") / args.example / "summary.json"
    output = args.output or source_path.with_name("report.html")
    if output.suffix.lower() != ".html":
        parser.error("Для --output укажите файл .html")
    for path in (source_path, args.evaluation):
        if path and (output.resolve() == path.resolve() or
                     (output.exists() and path.exists() and output.samefile(path))):
            parser.error("Выход совпадает со входным файлом")
    try:
        if args.data:
            snapshot = load_json(args.data)
        elif demo:
            snapshot = example_snapshot(args.example)
        else:
            snapshot = {
                "summary": load_json(args.summary),
                "evaluation": load_json(args.evaluation) if args.evaluation else None,
            }
        if demo and output == source_path.with_name("report.html"):
            publish_example(snapshot, output.parent)
        else:
            write_dashboard(snapshot, output)
    except (OSError, TypeError, KeyError, ValueError) as exc:
        parser.error(f"Не удалось собрать отчёт. {exc}")
    print(f"HTML: {output}")


if __name__ == "__main__":
    main()
