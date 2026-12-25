import logging
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from scripts.run_fetch import load_companies
from src.db.models import CompanyCards
from src.extractor.extractor import ExtractedCard, build_card_key, parse_raw_file

RAW_DIR = Path("data/raw")
COMPANIES_PATH = "data/companies.csv"
LOG_DIR = Path("logs")
CONFLICT_CONSTRAINT = "uq_company_cards_company_source_card_key"
BATCH_SIZE = 500

logger = logging.getLogger(__name__)


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    log_path = (LOG_DIR / "run_extract.log").resolve()
    has_file_handler = any(
        isinstance(handler, logging.FileHandler)
        and Path(handler.baseFilename) == log_path
        for handler in root_logger.handlers
    )
    if not has_file_handler:
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)
    has_console_handler = any(
        isinstance(handler, logging.StreamHandler)
        and not isinstance(handler, logging.FileHandler)
        for handler in root_logger.handlers
    )
    if not has_console_handler:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)
        root_logger.addHandler(console_handler)


def card_to_row(card: ExtractedCard) -> dict:
    card_key = build_card_key(card.company_id, card.source, card.url)
    return {
        "company_id": card.company_id,
        "card_key": card_key,
        "raw_file": card.raw_file,
        "name": card.name,
        "own_domain": card.own_domain,
        "address": card.address,
        "city": card.city,
        "schedule": card.schedule,
        "services": card.services,
        "url": card.url,
        "scraped_at": card.scraped_at,
        "source": card.source,
    }


def collect_cards(raw_dir: Path, companies: dict[str, dict]) -> tuple[list[dict], int]:
    raw_files = sorted(raw_dir.glob("*.json")) if raw_dir.exists() else []
    rows: list[dict] = []
    seen: set[tuple[str, str, str]] = set()

    for file_path in raw_files:
        cards = parse_raw_file(file_path, companies)
        for card in cards:
            key = (card.company_id, card.source, card.url)
            if key in seen:
                logger.debug("Дубль в сырых файлах пропущен: %s", key)
                continue
            seen.add(key)
            rows.append(card_to_row(card))

    return rows, len(raw_files)


def insert_cards(rows: list[dict]) -> int:
    if not rows:
        return 0

    from src.db.session import SessionLocal

    inserted_total = 0
    with SessionLocal() as session:
        try:
            for start in range(0, len(rows), BATCH_SIZE):
                batch = rows[start : start + BATCH_SIZE]
                stmt = (
                    insert(CompanyCards)
                    .values(batch)
                    .on_conflict_do_nothing(constraint=CONFLICT_CONSTRAINT)
                )
                result = session.execute(stmt)
                inserted_total += result.rowcount or 0
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Ошибка записи в PostgreSQL, транзакция откачена")
            raise

    return inserted_total


def main() -> None:
    setup_logging()
    logger.info("Запуск офлайн-извлечения карточек из %s", RAW_DIR)

    try:
        companies = {c["company_id"]: c for c in load_companies(COMPANIES_PATH)}
        rows, files_count = collect_cards(RAW_DIR, companies)
        inserted = insert_cards(rows)
    except Exception:
        logger.exception("Ошибка офлайн-извлечения карточек из %s", RAW_DIR)
        raise
    skipped = len(rows) - inserted

    logger.info(
        "Готово: файлов обработано=%d, карточек извлечено=%d, добавлено в БД=%d, пропущено дублей=%d",
        files_count,
        len(rows),
        inserted,
        skipped,
    )


if __name__ == "__main__":
    main()
