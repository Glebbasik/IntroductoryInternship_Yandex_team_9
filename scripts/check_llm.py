"""Проверить API и отправить модели одну реальную пару из выгрузки проекта."""

import json

from scripts.run_candidates import CONTROL_PAIRS, CSV_PATH, load_cards
from src.matcher import build_pairs, classify_pairs
from src.matcher.model import ModelConfig, ModelError, check_model


def main() -> None:
    try:
        config = ModelConfig.from_env()
        check_model(config)
    except ModelError as exc:
        raise SystemExit(str(exc)) from exc
    cards = [card for card in load_cards(CSV_PATH) if card["url"] in CONTROL_PAIRS["StarFitness"]]
    pairs = build_pairs(cards)
    if len(pairs) != 1:
        raise SystemExit("В выгрузке не найдена контрольная пара StarFitness")
    result = next(classify_pairs(cards, pairs, config=config))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["reason"].startswith("Техническая ошибка:"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
