"""Первый прогон на data/extracted_websites.csv и выборка для локальной модели."""

import csv
import json
import logging
from pathlib import Path

from src.matcher.candidates import CandidatePair, build_pairs
from src.matcher.model import ModelRequest, classify_pair
from src.normalizer import normalize_card

CSV_PATH = Path("data/extracted_websites.csv")
OUTPUT = Path("output/candidates")
logger = logging.getLogger(__name__)

# URL нужны только для проверки уже отобранных пар, на правила отбора не влияют.
CONTROL_PAIRS = {
    "StarFitness": ("https://starfitclub.ru/", "https://2gis.ru/firm/70000001059508759"),
    "A-Fitness": ("https://2gis.ru/firm/5348553839042184", "https://2gis.ru/firm/70000001075705456"),
    "Север": ("https://2gis.ru/firm/70000001019198709", "https://2gis.ru/firm/70000001097020086"),
}


def load_cards(path: Path) -> list[dict]:
    """Один URL источника — одна карточка. ID равен номеру первой записи (с 1)."""
    by_url = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        for index, row in enumerate(csv.DictReader(file), start=1):
            url = row["URL"].strip()
            source = row["источник"].strip()
            key = (source, url or index)
            if key not in by_url:
                by_url[key] = {
                    "card_id": index, "url": url, "source": source, **normalize_card(row),
                }
                continue

            card = by_url[key]
            logger.info("Повтор URL %s в записях %d и %d", url, card["card_id"], index)
            # У одной карточки из разных поисковых запросов могут различаться сайты.
            other = normalize_card(row)
            for field, value in other["raw"].items():
                if value and value != card["raw"][field]:
                    previous = card["raw"][field]
                    card["raw"][field] = f"{previous} | {value}" if previous else value
            card.update(normalize_card(card["raw"]))
            if "|" in (card["norm"]["own_domain"] or ""):
                card["norm"]["own_domain"] = None
                card["flags"].append("conflicting_domains")
                logger.warning("Для %s домены расходятся, отбор по ним отключён", url)
    return list(by_url.values())


def write_pairs(
    cards: list[dict], pairs: list[CandidatePair], output: Path
) -> list[ModelRequest]:
    """Записать все запросы и вернуть три примера для пробного запуска."""
    by_id = {card["card_id"]: card for card in cards}
    controls = {frozenset(urls): name for name, urls in CONTROL_PAIRS.items()}
    sample = {}
    with (output / "candidates.jsonl").open("w", encoding="utf-8") as file:
        for pair in pairs:
            left, right = by_id[pair["left_id"]], by_id[pair["right_id"]]
            record = ModelRequest(**pair, left=left, right=right)
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
            name = controls.get(frozenset((left["url"], right["url"])))
            if name:
                sample[name] = record
                logger.info("%s: %s", name, pair)
    missing = CONTROL_PAIRS.keys() - sample.keys()
    if missing:
        raise ValueError(f"В кандидатах отсутствуют контрольные пары: {sorted(missing)}")
    requests = [sample[name] for name in CONTROL_PAIRS]
    with (output / "sample.jsonl").open("w", encoding="utf-8") as file:
        for request in requests:
            file.write(json.dumps(request, ensure_ascii=False) + "\n")
    return requests


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(OUTPUT / "run.log", mode="w", encoding="utf-8"),
        ],
    )
    cards = load_cards(CSV_PATH)
    pairs = build_pairs(cards)
    sample = write_pairs(cards, pairs, OUTPUT)
    for request in sample:
        label = classify_pair(request)
        logger.info(
            "Пара %s–%s: %s", request["left_id"], request["right_id"],
            label if label is not None else "заглушка, классификация не выполнялась",
        )
    logger.info("Результаты в %s. Контрольных пар: %d", OUTPUT, len(sample))


if __name__ == "__main__":
    main()
