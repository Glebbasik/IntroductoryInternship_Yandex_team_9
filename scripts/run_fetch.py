import csv
import json
import os
import time
from pathlib import Path

from src.collector.fetcher import fetch_page
from src.collector.storage import _raw_file_path, is_url_saved, log_error, save_raw_response
from src.collector.twogis import fetch_twogis_cards
from src.extractor.extractor import extract_from_html

EXTRACTED_PATH = Path("data/extracted_websites.csv")
FIELDNAMES = [
    "company_id",
    "название",
    "собственный домен",
    "адрес точки",
    "город",
    "график",
    "услуги",
    "URL",
    "дата",
    "источник",
]


def load_companies(file_path: str) -> list[dict]:
    companies = []

    with open(file_path, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            row["company_id"] = (row.get("company_id") or "").strip()
            row["name"] = (row.get("name") or "").strip()
            row["city"] = (row.get("city") or "").strip()
            row["website"] = (row.get("website") or "").strip()
            companies.append(row)

    return companies


def prepare_url(website: str) -> str:
    website = website.strip()

    if not website.startswith(("http://", "https://")):
        website = "https://" + website

    return website


def load_already_extracted_ids(path: Path = EXTRACTED_PATH) -> set[tuple[str, str]]:
    seen = set()
    if not path.exists() or path.stat().st_size == 0:
        return seen

    with open(path, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        for row in reader:
            cid = (row.get("company_id") or "").strip()
            src = (row.get("источник") or "").strip()
            if cid:
                seen.add((cid, src))

    return seen


def append_extracted(company_id: str, record: dict, path: Path = EXTRACTED_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = path.exists()

    row = {"company_id": company_id, **record}
    with open(path, "a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDNAMES, extrasaction="ignore")
        if not file_exists or path.stat().st_size == 0:
            writer.writeheader()
        writer.writerow(row)


def process_website(company: dict, seen_extracted: set[tuple[str, str]]) -> str:
    source = "official_website"
    company_id = company["company_id"]
    name = company["name"]
    website = company["website"]

    if (company_id, source) in seen_extracted:
        return "already_extracted"

    if not website:
        print(f"  [WEB] Пропускаем {name} ({company_id}): не указан сайт в исходнике.")
        log_error(
            company_id=company_id,
            url="",
            error="Missing website in input CSV",
            http_status=None,
            source=source,
        )
        return "failed"

    url = prepare_url(website)

    if is_url_saved(company_id, url, source=source):
        raw_path = _raw_file_path(company_id, url, source=source)
        if raw_path.exists():
            try:
                with open(raw_path, "r", encoding="utf-8") as file:
                    raw_data = json.load(file)
                html = raw_data.get("raw_content") or ""
                page_url = raw_data.get("final_url") or raw_data.get("url") or url
                record = extract_from_html(
                    html=html,
                    page_url=page_url,
                    city=company.get("city", ""),
                    fallback_domain=company.get("website", ""),
                    fallback_name=company.get("name", ""),
                    source=source,
                )
                append_extracted(company_id, record)
                seen_extracted.add((company_id, source))
                return "extracted_cached"
            except Exception as parse_err:
                print("  [WEB] Ошибка парсинга кэша:", parse_err)
                log_error(
                    company_id=company_id,
                    url=url,
                    error=f"Extract error (cached): {parse_err}",
                    http_status=200,
                    source=source,
                )
                return "failed"
        return "skipped"

    print(f"  [WEB] Загружаем {url}...")
    result = fetch_page(url)
    status = result["http_status"]
    error = result["error"]

    if status is not None and result["raw_content"] is not None:
        file_path = save_raw_response(company_id, source, result)
        print("  [WEB] Сохранён ответ:", file_path)

    if error is None and status is not None and 200 <= status < 300:
        print("  [WEB] Успешно! Статус:", status, "| Размер HTML:", len(result["raw_content"]))
        try:
            record = extract_from_html(
                html=result["raw_content"] or "",
                page_url=result["final_url"] or url,
                city=company.get("city", ""),
                fallback_domain=company.get("website", ""),
                fallback_name=company.get("name", ""),
                source=source,
            )
            append_extracted(company_id, record)
            seen_extracted.add((company_id, source))
            return "downloaded_and_extracted"
        except Exception as parse_err:
            print("  [WEB] Ошибка парсинга:", parse_err)
            log_error(
                company_id=company_id,
                url=url,
                error=f"Extract error: {parse_err}",
                http_status=status,
                source=source,
            )
            return "failed"

    print("  [WEB] Ошибка загрузки:", error if error is not None else f"HTTP {status}")
    log_error(
        company_id=company_id,
        url=url,
        error=error if error is not None else f"HTTP error: {status}",
        http_status=status,
        source=source,
    )
    return "failed"


def process_twogis(company: dict, seen_extracted: set[tuple[str, str]], api_key: str) -> str:
    source = "2gis"
    company_id = company["company_id"]

    if (company_id, source) in seen_extracted:
        return "already_extracted"

    if not api_key:
        return "no_key"

    print("  [2GIS] Запрашиваем карточки...")
    try:
        cards, raw_entry = fetch_twogis_cards(
            company_id=company_id,
            company_name=company["name"],
            city=company.get("city", ""),
            fallback_domain=company.get("website", ""),
            api_key=api_key,
        )

        if raw_entry is not None:
            file_path = save_raw_response(company_id, source, raw_entry)
            print("  [2GIS] Сохранён ответ:", file_path)
            if raw_entry.get("error"):
                log_error(
                    company_id=company_id,
                    url=raw_entry.get("url", ""),
                    error=raw_entry["error"],
                    http_status=raw_entry.get("http_status"),
                    source=source,
                )
                return "failed"

        for card in cards:
            append_extracted(company_id, card)
        seen_extracted.add((company_id, source))
        return f"extracted ({len(cards)} cards)"
    except Exception as err:
        print("  [2GIS] Ошибка:", err)
        log_error(
            company_id=company_id,
            url="",
            error=f"2GIS error: {err}",
            http_status=None,
            source=source,
        )
        return "failed"


if __name__ == "__main__":
    companies = load_companies("data/companies.csv")
    api_key = (os.getenv("TWOGIS_API_KEY") or "").strip()
    seen_extracted = load_already_extracted_ids()

    if not api_key:
        print("Внимание: переменная окружения TWOGIS_API_KEY не задана — этап 2ГИС будет пропущен.")

    total = len(companies)
    web_ok = 0
    web_fail = 0
    gis_ok = 0
    gis_fail = 0

    print("\nНачинаем сбор данных (сайты + 2ГИС):\n")

    for company in companies:
        print(f"Компания: {company['name']} ({company['company_id']})")

        web_status = process_website(company, seen_extracted)
        print(f"  WEB статус: {web_status}")
        if web_status in ("downloaded_and_extracted", "extracted_cached", "already_extracted"):
            web_ok += 1
        elif web_status == "failed":
            web_fail += 1

        gis_status = process_twogis(company, seen_extracted, api_key)
        print(f"  2GIS статус: {gis_status}")
        if gis_status.startswith("extracted") or gis_status == "already_extracted":
            gis_ok += 1
        elif gis_status == "failed":
            gis_fail += 1

        print("-" * 40)
        time.sleep(2)

    print("\n" + "=" * 40)
    print("СБОР ДАННЫХ ЗАВЕРШЁН")
    print("=" * 40)
    print("Всего компаний:", total)
    print("WEB успешно/уже в CSV:", web_ok, "| Ошибок WEB:", web_fail)
    print("2GIS успешно/уже в CSV:", gis_ok, "| Ошибок 2GIS:", gis_fail)
    print("Итоговый файл:", EXTRACTED_PATH)