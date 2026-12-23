"""Подготовка исходных карточек перед отбором пар."""

from collections import defaultdict
from collections.abc import Iterable, Mapping

from src.normalizer import normalize_card

CSV_FIELDS = {
    "company_id": "company_id",
    "название": "name",
    "собственный домен": "own_domain",
    "адрес точки": "address",
    "город": "city",
    "график": "schedule",
    "услуги": "services",
    "URL": "url",
    "дата": "scraped_at",
    "источник": "source",
}


def _fields(row):
    """Имена полей парсера и БД уже совпадают с CompanyCards."""
    if "url" in row:
        return dict(row)
    # Совместимость с переданными вручную строками старой выгрузки.
    return {CSV_FIELDS.get(key, key): value for key, value in row.items()}


def _group_rows(rows):
    groups = defaultdict(list)
    for number, row in enumerate(rows, start=1):
        fields = _fields(row)
        try:
            url = fields["url"]
            address = fields["address"]
            query_id = fields["company_id"]
        except KeyError as exc:
            raise ValueError(f"Запись {number}: нет столбца {exc.args[0]}") from exc
        if not url or not url.strip():
            raise ValueError(f"Запись {number}: пустой URL для card_id")
        if not query_id or not query_id.strip():
            raise ValueError(f"Запись {number}: пустой company_id")

        # Сравниваем исходные значения до нормализации, независимо от запроса.
        source = {"row_number": number, "raw": dict(row)}
        if fields.get("id") is not None:
            source["db_id"] = fields["id"]
        groups[url, address].append(source)
    return groups


def _prepare_card(sources):
    rows = [_fields(source["raw"]) for source in sources]
    raw = rows[0]
    query_ids = list(dict.fromkeys(row["company_id"] for row in rows))

    # Нормализатор сам убирает одинаковые варианты, в том числе www и https.
    # В raw оставляем первую запись, а в журнале сохраняем все оригиналы.
    domains = [row.get("own_domain") for row in rows]
    combined = " | ".join(domain for domain in domains if domain)
    result = normalize_card({**raw, "own_domain": combined})
    if result is None:
        return None
    norm = result["norm"]
    flags = result["flags"]
    if len(rows) > 1:
        flags.append("duplicate")
    if "|" in (norm["own_domain"] or ""):
        norm["own_domain"] = None
        flags.append("domain_conflict")

    return {
        "card_id": raw["url"],
        "url": raw["url"],
        "source": raw.get("source"),
        "query_ids": query_ids,
        "raw": raw,
        "norm": norm,
        "flags": flags,
    }


def prepare_cards(rows: Iterable[Mapping[str, object]]) -> tuple[list[dict], list[dict]]:
    """Вернуть карточки и журнал проблем в порядке первого появления во входных данных.

    Нумерация начинается с 1, ID из БД хранится отдельно. URL пригоден для
    card_id, только если после объединения повторов он уникален.
    """
    groups = _group_rows(rows)
    seen_urls = set()
    cards, issues = [], []
    for (url, _), sources in groups.items():
        if url in seen_urls:
            raise ValueError(f"URL {url} встречается с разными адресами и не уникален для card_id")
        seen_urls.add(url)

        card = _prepare_card(sources)
        if card is None:
            continue
        cards.append(card)
        if card["flags"]:
            issues.append({
                "card_id": card["card_id"],
                "flags": card["flags"].copy(),
                "sources": sources,
            })
    return cards, issues
