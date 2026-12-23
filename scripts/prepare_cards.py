"""Подготовить карточки из company_cards или напрямую из data/raw."""

import argparse
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from src.matcher.cards import prepare_cards

OUTPUT = Path("output/prepared")
SAMPLE_PATH = Path("examples/cards_sample.json")
SAMPLE_IDS = (
    "https://fitground.ru/",
    "https://2gis.ru/firm/70000001007231799",
    "https://2gis.ru/firm/5348553839042184",
    "https://2gis.ru/firm/70000001075705456",
)


def read_db():
    # Импортируем подключение здесь, чтобы режим raw работал и без .env.
    from sqlalchemy import select
    from src.db.models import CompanyCards
    from src.db.session import SessionLocal

    statement = select(CompanyCards.__table__).order_by(CompanyCards.id)
    with SessionLocal() as session:
        return [dict(row) for row in session.execute(statement).mappings()]


def read_raw(raw_dir=Path("data/raw"), companies_path=Path("data/companies.csv")):
    from scripts.run_fetch import load_companies
    from src.extractor.extractor import parse_raw_file

    companies = {c["company_id"]: c for c in load_companies(companies_path)}
    rows = []
    for path in sorted(raw_dir.glob("*.json")):
        for card in parse_raw_file(path, companies):
            rows.append(asdict(card))
    return rows


def encode_value(value):
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Неподдерживаемый тип: {type(value).__name__}")


def save_json(path, records):
    text = json.dumps(records, ensure_ascii=False, indent=2, default=encode_value)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    print(f"{path}: {len(records)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["db", "raw"], default="db")
    args = parser.parse_args()
    rows = read_db() if args.source == "db" else read_raw()
    if not rows:
        raise SystemExit(f"Источник {args.source} пуст. Проверьте company_cards или data/raw.")

    cards, issues = prepare_cards(rows)
    by_id = {c["card_id"]: c for c in cards}
    print(f"Источник: {args.source}. Записей: {len(rows)}. Уникальных ID: {len(by_id)}")
    for issue in issues:
        if "duplicate" in issue["flags"]:
            ids = [s.get("db_id", s["row_number"]) for s in issue["sources"]]
            print(f"Повтор: {issue['card_id']}, записи {ids}, отметки {issue['flags']}")

    save_json(OUTPUT / "cards.json", cards)
    save_json(OUTPUT / "issues.json", issues)
    sample = [by_id[url] for url in SAMPLE_IDS if url in by_id]
    if len(sample) == len(SAMPLE_IDS):
        save_json(SAMPLE_PATH, sample)
    else:
        print("Некоторые контрольные URL отсутствуют. Файл примера не обновлён.")


if __name__ == "__main__":
    main()
