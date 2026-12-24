"""Локальный отбор по рубрикам 2ГИС. Запуск из корня: poetry run python -m scripts.filter_fitness

Читает output/clean/cards.json. Пишет только свои результаты в output/fitness/.
Рубрики 2ГИС не применяются к Яндекс Картам и официальным сайтам.
"""

import csv
import json
from collections import Counter
from pathlib import Path

from src.matcher.candidates import build_pairs

INPUT = Path("output/clean/cards.json")
OUT = Path("output/fitness")
GOLD = Path("tests/fixtures/gold.csv")

# Сравниваем целые рубрики, без учета регистра и различия е/ё.
TARGET = {"фитнес-клубы", "тренажерные залы"}
RELATED = {
    "спортивные секции", "бассейны", "центры йоги", "аквааэробика",
    "аренда спортивных площадок", "обучение танцам", "занятия лфк",
}
# Противоречивые сочетания лучше проверить вручную.
CONFLICT = {"мфц", "банки", "обмен валюты", "легковой автосервис", "шиномонтаж"}


def categories(card):
    values = card["raw"].get("services") or []
    if isinstance(values, str):
        values = values.split("|")
    return {" ".join(v.casefold().replace("ё", "е").split()) for v in values if v and v.strip()}


def classify(card):
    if card["source"] != "2gis":
        return "keep"
    labels = categories(card)
    if labels & TARGET:
        return "review" if labels & CONFLICT else "keep"
    if not labels or labels & RELATED:
        return "review"
    return "other"


def save_json(name, data):
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    (OUT / name).write_text(text, encoding="utf-8")


def split_gold(cards):
    # Отбор зависит только от наличия URL, даже если алгоритм пропустил пару.
    with GOLD.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        columns = reader.fieldnames
    urls = {c["url"] for c in cards}
    available, missing = [], []
    for row in rows:
        destination = available if {row["left_id"], row["right_id"]} <= urls else missing
        destination.append(row)
    for name, group in [("gold_available.csv", available), ("gold_missing.csv", missing)]:
        with (OUT / name).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=columns)
            writer.writeheader()
            writer.writerows(group)
    print(f"Доступно эталонных пар: {len(available)} из {len(rows)}")


def main():
    if not INPUT.is_file():
        raise SystemExit(f"Нет {INPUT}. Запускай из корня проекта после подготовки карточек.")
    cards = json.loads(INPUT.read_text(encoding="utf-8"))
    if not cards or len({c["card_id"] for c in cards}) != len(cards):
        raise SystemExit("Пустая выборка или есть повторяющиеся card_id.")
    groups = {"keep": [], "review": [], "other": []}
    by_query = Counter()
    overlaps = 0
    for card in cards:
        bucket = classify(card)
        groups[bucket].append(card)
        if card["source"] == "2gis":
            labels = categories(card)
            overlaps += TARGET <= labels
            for query in set(card.get("query_ids", [])):
                by_query[query, bucket] += 1
    kept = groups["keep"]
    before, after = len(build_pairs(cards)), len(build_pairs(kept))
    OUT.mkdir(parents=True, exist_ok=True)
    save_json("cards.json", kept)
    save_json("review.json", groups["review"])
    save_json("other.json", groups["other"])
    print(f"Карточек: {len(cards)} -> {len(kept)}")
    print("Осталось по источникам:", dict(Counter(c["source"] for c in kept)))
    print("2ГИС с обеими целевыми рубриками:", overlaps)
    print("На проверку:", len(groups["review"]))
    print("Другие рубрики:", len(groups["other"]))
    print(f"Пар для модели: {before} -> {after}")
    print("До 1000 осталось:", max(0, 1000 - len(kept)))
    for query in ("c03", "c82", "c44"):
        print(query, {k: by_query[query, k] for k in groups})
    if GOLD.is_file():
        split_gold(kept)
    print("Результаты:", OUT)


if __name__ == "__main__":
    main()
