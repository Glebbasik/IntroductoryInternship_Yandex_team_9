import argparse

from sqlalchemy import select

from src.db.models import CompanyCards
from src.db.session import SessionLocal


def show_count() -> None:
    with SessionLocal() as session:
        count = session.query(CompanyCards).count()
    print(f"Карточек в базе: {count}")


def show_cards(limit: int | None) -> None:
    statement = select(CompanyCards).order_by(
        CompanyCards.company_id,
        CompanyCards.source,
        CompanyCards.id,
    )
    if limit is not None:
        statement = statement.limit(limit)

    with SessionLocal() as session:
        cards = session.scalars(statement).all()

    if not cards:
        print("В базе пока нет карточек.")
        return

    print(f"Карточек показано: {len(cards)}")
    for card in cards:
        print("\n" + "-" * 80)
        for column in CompanyCards.__table__.columns:
            print(f"{column.name}: {getattr(card, column.name)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Просмотр карточек в PostgreSQL.")
    parser.add_argument(
        "--count",
        action="store_true",
        help="показать только количество карточек",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="показать не более указанного количества карточек",
    )
    args = parser.parse_args()

    if args.limit is not None and args.limit < 1:
        parser.error("--limit должен быть положительным числом")

    if args.count:
        show_count()
    else:
        show_cards(args.limit)


if __name__ == "__main__":
    main()
