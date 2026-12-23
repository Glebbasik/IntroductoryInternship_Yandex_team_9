"""Собрать компоненты из карточек CSV и сохранённых ответов модели."""

import json
from pathlib import Path

from scripts.run_candidates import CSV_PATH, OUTPUT as CANDIDATES, load_cards
from src.graph import build_components

PREDICTIONS = CANDIDATES / "predictions.jsonl"
OUTPUT = Path("output/graph")


def main() -> None:
    cards = load_cards(CSV_PATH)
    if not PREDICTIONS.is_file():
        raise SystemExit(
            f"Нет файла {PREDICTIONS}. Сначала выполните "
            "poetry run python -m scripts.run_candidates --classify all"
        )
    with PREDICTIONS.open(encoding="utf-8") as file:
        components, review = build_components(cards, map(json.loads, file))

    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, rows in (("components.json", components), ("review.json", review)):
        (OUTPUT / name).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        f"Карточек {len(cards)}, компонент {len(components)}, "
        f"пар для проверки {len(review)}. Результаты в {OUTPUT}"
    )


if __name__ == "__main__":
    main()
