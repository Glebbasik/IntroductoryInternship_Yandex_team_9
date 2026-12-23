"""Отбор пар из data/extracted_websites.csv и классификация через локальную Ollama."""

import argparse
import csv
import json
import logging
from pathlib import Path

from src.matcher.batch import classify_file
from src.matcher.candidates import CandidatePair, build_pairs
from src.matcher.model import ModelConfig, ModelError, ModelRequest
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
            normalized = normalize_card(row)
            if normalized is None or not normalized["norm"]["city"]:
                logger.info("Запись %d пропущена: Санкт-Петербург не подтверждён", index)
                continue
            url = row["URL"].strip()
            source = row["источник"].strip()
            key = (source, url or index)
            if key not in by_url:
                by_url[key] = {
                    "card_id": index, "url": url, "source": source, **normalized,
                }
                continue

            card = by_url[key]
            logger.info("Повтор URL %s в записях %d и %d", url, card["card_id"], index)
            # У одной карточки из разных поисковых запросов могут различаться сайты.
            for field, value in normalized["raw"].items():
                if value and value != card["raw"][field]:
                    previous = card["raw"][field]
                    card["raw"][field] = f"{previous} | {value}" if previous else value
            merged = normalize_card(card["raw"])
            if merged is None:
                raise ValueError(f"После объединения изменился город карточки {url}")
            card.update(merged)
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


def write_review(cards: list[dict], predictions: Path, target: Path) -> None:
    """Собрать неоднозначные пары для ручной проверки, сохраняя исходные метки."""
    by_id = {card["card_id"]: card for card in cards}
    count = 0
    with predictions.open(encoding="utf-8") as results, target.open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.writer(file)
        writer.writerow([
            "left_id", "right_id", "label", "review_reasons",
            "left_name", "left_address", "right_name", "right_address",
        ])
        for line in results:
            row = json.loads(line)
            left, right = by_id[row["left_id"]], by_id[row["right_id"]]
            reasons = {"missing_address", "multiple_addresses"}.intersection(
                left["flags"] + right["flags"]
            )
            # Перед объединением точек проверяем даже уверенные ответы модели.
            if row["label"] in ("unclear", "same_location"):
                reasons.add(row["label"])
            if not reasons:
                continue
            fields = [
                card["norm"][key] or "" for card in (left, right) for key in ("name", "address")
            ]
            # Не позволяем таблицам интерпретировать текст из карточек как формулы.
            safe = ["'" + s if s.startswith(("=", "+", "-", "@")) else s for s in fields]
            writer.writerow([
                row["left_id"], row["right_id"], row["label"], " | ".join(sorted(reasons)), *safe,
            ])
            count += 1
    logger.info("Пар для ручной проверки: %d. Файл %s", count, target)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--classify", choices=("sample", "all"),
        help="Отправить в Ollama три контрольные пары (sample) или все пары (all)",
    )
    args = parser.parse_args(argv)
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
    logger.info("Результаты в %s. Контрольных пар: %d", OUTPUT, len(sample))
    if args.classify:
        source = "sample.jsonl" if args.classify == "sample" else "candidates.jsonl"
        target = "sample_predictions.jsonl" if args.classify == "sample" else "predictions.jsonl"
        try:
            classify_file(OUTPUT / source, OUTPUT / target, ModelConfig.from_env())
        except ModelError as error:
            logger.error("%s", error)
            raise SystemExit(1) from error
        if args.classify == "all":
            write_review(cards, OUTPUT / target, OUTPUT / "review.csv")


if __name__ == "__main__":
    main()
