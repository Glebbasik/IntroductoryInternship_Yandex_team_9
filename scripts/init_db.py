import hashlib
import logging

from sqlalchemy import inspect, text

from src.db.models import CompanyCards
from src.extractor.extractor import build_card_key
from src.db.session import engine

logger = logging.getLogger(__name__)


def migrate_company_cards() -> None:
    """Bring existing PostgreSQL tables in line with the current card model."""
    table_name = CompanyCards.__tablename__
    expected_constraint = "uq_company_cards_company_source_card_key"
    old_constraints = {
        "uq_company_cards_url_address_run_tag",
        "uq_company_cards_company_source_url_address",
    }

    with engine.begin() as connection:
        inspector = inspect(connection)
        if not inspector.has_table(table_name):
            CompanyCards.__table__.create(connection)
            return

        columns = {column["name"]: column for column in inspector.get_columns(table_name)}
        constraints = inspector.get_unique_constraints(table_name)
        unique_names = {constraint["name"] for constraint in constraints}
        if "id" not in columns:
            legacy_primary_key_names = {
                "company_cards_pkey",
                "company_cards_company_id_key",
            }
            primary_key = inspector.get_pk_constraint(table_name)
            legacy_company_id_primary_key = (
                primary_key.get("constrained_columns") == ["company_id"]
                and "INT" in str(columns["company_id"]["type"]).upper()
            )
            known_legacy_schema = legacy_company_id_primary_key or any(
                constraint["name"] in old_constraints for constraint in constraints
            )
            if (
                primary_key.get("name") not in legacy_primary_key_names
                or not known_legacy_schema
            ):
                raise RuntimeError(
                    "Неизвестная схема первичного ключа company_cards; "
                    "структура таблицы не изменена"
                )
            old_primary_key = primary_key.get("name")
            if old_primary_key:
                connection.execute(
                    text(f'ALTER TABLE "{table_name}" DROP CONSTRAINT "{old_primary_key}"')
                )
            connection.execute(text(f'ALTER TABLE "{table_name}" ADD COLUMN id SERIAL'))
            connection.execute(text(f'ALTER TABLE "{table_name}" ADD PRIMARY KEY (id)'))
            columns = {
                column["name"]: column
                for column in inspect(connection).get_columns(table_name)
            }

        if "raw_file" not in columns:
            connection.execute(
                text(f'ALTER TABLE "{table_name}" ADD COLUMN raw_file TEXT')
            )
            connection.execute(
                text(f'UPDATE "{table_name}" SET raw_file = \'\' WHERE raw_file IS NULL')
            )
            connection.execute(
                text(f'ALTER TABLE "{table_name}" ALTER COLUMN raw_file SET NOT NULL')
            )
            columns = {
                column["name"]: column
                for column in inspect(connection).get_columns(table_name)
            }

        if "card_key" not in columns:
            connection.execute(
                text(f'ALTER TABLE "{table_name}" ADD COLUMN card_key VARCHAR(64)')
            )
            rows = connection.execute(
                text(f'SELECT id, company_id, source, url FROM "{table_name}" ORDER BY id')
            ).mappings()
            card_keys: dict[tuple[str, str, str], str] = {}
            for row in rows:
                company_id = str(row["company_id"])
                source = str(row["source"])
                url = str(row["url"])
                identity = (company_id, source, url)
                card_key = card_keys.get(identity)
                if card_key is None:
                    card_key = build_card_key(company_id, source, url)
                    card_keys[identity] = card_key
                else:
                    logger.warning(
                        "Существующий дубликат сохранён: company_id=%s source=%s url=%s id=%s",
                        company_id,
                        source,
                        url,
                        row["id"],
                    )
                    legacy_identity = f"{company_id}\0{source}\0{url}\0legacy-id={row['id']}"
                    card_key = hashlib.sha256(legacy_identity.encode("utf-8")).hexdigest()
                connection.execute(
                    text(f'UPDATE "{table_name}" SET card_key = :card_key WHERE id = :id'),
                    {
                        "card_key": card_key,
                        "id": row["id"],
                    },
                )
            connection.execute(
                text(f'ALTER TABLE "{table_name}" ALTER COLUMN card_key SET NOT NULL')
            )
            columns = {
                column["name"]: column
                for column in inspect(connection).get_columns(table_name)
            }

        company_id_type = str(columns["company_id"]["type"]).upper()
        if "CHAR" not in company_id_type and "TEXT" not in company_id_type:
            # В старой схеме SERIAL генерировал ID организации вместо ID карточки.
            connection.execute(text('ALTER TABLE company_cards ALTER COLUMN company_id DROP DEFAULT'))
            connection.execute(
                text(
                    f'ALTER TABLE "{table_name}" ALTER COLUMN company_id '
                    "TYPE VARCHAR(50) USING company_id::text"
                )
            )

        obsolete_constraints = {
            constraint["name"]
            for constraint in constraints
            if constraint["name"] in old_constraints
            or constraint["column_names"] == ["url", "address"]
        }
        for old_name in obsolete_constraints:
            connection.execute(
                text(f'ALTER TABLE "{table_name}" DROP CONSTRAINT "{old_name}"')
            )

        if expected_constraint not in unique_names:
            connection.execute(
                text(
                    f'ALTER TABLE "{table_name}" ADD CONSTRAINT "{expected_constraint}" '
                    "UNIQUE (company_id, source, card_key)"
                )
            )

        indexes = {index["name"] for index in inspector.get_indexes(table_name)}
        if "ix_company_cards_company_id" not in indexes:
            connection.execute(
                text(
                    f'CREATE INDEX ix_company_cards_company_id ON "{table_name}" (company_id)'
                )
            )


def main() -> None:
    CompanyCards.__table__.create(engine, checkfirst=True)
    migrate_company_cards()


if __name__ == "__main__":
    main()
