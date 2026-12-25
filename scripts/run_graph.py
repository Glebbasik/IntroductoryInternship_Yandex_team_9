"""Собрать компоненты из карточек CSV или JSON и сохранённых ответов модели."""

import argparse
import json
from pathlib import Path

from scripts.run_candidates import CSV_PATH, OUTPUT as CANDIDATES, load_cards
from src.graph import build_graph

PREDICTIONS = CANDIDATES / "predictions.jsonl"
OUTPUT = Path("output/graph")


def main(argv=()) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cards", type=Path, default=CSV_PATH)
    parser.add_argument("--predictions", type=Path, default=PREDICTIONS)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    cards = load_cards(args.cards)
    if not args.predictions.is_file():
        raise SystemExit(
            f"Нет файла {args.predictions}. Сначала выполните "
            "poetry run python -m scripts.run_candidates --classify all"
        )
    with args.predictions.open(encoding="utf-8") as file:
        graph = build_graph(cards, map(json.loads, file))

    args.output.mkdir(parents=True, exist_ok=True)
    for name, rows in (
        ("components.json", graph.components), ("review.json", graph.review),
        ("graph_links.json", graph.links),
    ):
        (args.output / name).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        f"Карточек {len(cards)}, компонент {len(graph.components)}, "
        f"пар для проверки {len(graph.review)}. Результаты в {args.output}"
    )


if __name__ == "__main__":
    main(None)
