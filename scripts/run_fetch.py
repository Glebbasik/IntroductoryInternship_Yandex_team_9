import csv
import json
import time
from pathlib import Path

from src.collector.fetcher import fetch_page
from src.collector.storage import _raw_file_path, is_url_saved, log_error, save_raw_response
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


def run_extract_from_raw(company: dict, url: str, source: str, seen_extracted: set[tuple[str, str]]) -> None:
    company_id = company["company_id"]
    if (company_id, source) in seen_extracted:
        return

    raw_path = _raw_file_path(company_id, url, source=source)
    if not raw_path.exists():
        return

    with open(raw_path, "r", encoding="utf-8") as file:
        raw_data = json.load(file)

    html = raw_data.get("raw_content") or ""
    page_url = raw_data.get("final_url") or raw_data.get("url") or url

    extracted = extract_from_html(
        html=html,
        page_url=page_url,
        city=company.get("city", ""),
        fallback_domain=company.get("website", ""),
        fallback_name=company.get("name", ""),
        source=source,
    )
    append_extracted(company_id, extracted)
    seen_extracted.add((company_id, source))


if __name__ == "__main__":
    companies = load_companies("data/companies.csv")
    source = "official_website"
    seen_extracted = load_already_extracted_ids()

    total = len(companies)
    downloaded = 0
    skipped = 0
    failed = 0
    extracted_count = 0

    print("\nНачинаем загрузку сайтов:\n")

    for company in companies:
        company_id = company["company_id"]
        name = company["name"]
        website = company["website"]

        if not website:
            print(f"Пропускаем {name} ({company_id}): не указан сайт в исходнике.")
            log_error(
                company_id=company_id,
                url="",
                error="Missing website in input CSV",
                http_status=None,
                source=source,
            )
            failed += 1
            print("-" * 40)
            continue

        url = prepare_url(website)

        if is_url_saved(company_id, url, source=source):
            print(f"Уже скачано ({name}), пропускаем загрузку.")
            skipped += 1
            try:
                before = len(seen_extracted)
                run_extract_from_raw(company, url, source, seen_extracted)
                if len(seen_extracted) > before:
                    extracted_count += 1
                    print("Доизвлекли поля из сохранённого HTML.")
            except Exception as parse_err:
                print("Ошибка парсинга кэша:", parse_err)
                log_error(
                    company_id=company_id,
                    url=url,
                    error=f"Extract error (cached): {parse_err}",
                    http_status=200,
                    source=source,
                )
            print("-" * 40)
            continue

        print(f"Загружаем {name} ({url})...")
        result = fetch_page(url)

        status = result["http_status"]
        error = result["error"]

        if status is not None and result["raw_content"] is not None:
            file_path = save_raw_response(company_id, source, result)
            print("Сохранён ответ:", file_path)

        if error is None and status is not None and 200 <= status < 300:
            print("Успешно!")
            print("Итоговый URL:", result["final_url"])
            print("HTTP статус:", status)
            print("Размер HTML:", len(result["raw_content"]))
            downloaded += 1

            try:
                before = len(seen_extracted)
                run_extract_from_raw(company, url, source, seen_extracted)
                if len(seen_extracted) > before:
                    extracted_count += 1
                    print("Поля извлечены и сохранены в:", EXTRACTED_PATH)
            except Exception as parse_err:
                print("Ошибка парсинга:", parse_err)
                log_error(
                    company_id=company_id,
                    url=url,
                    error=f"Extract error: {parse_err}",
                    http_status=status,
                    source=source,
                )
        else:
            print("Ошибка загрузки!")
            if error is not None:
                print("Причина:", error)
            else:
                print("HTTP статус:", status)

            log_error(
                company_id=company_id,
                url=url,
                error=error if error is not None else f"HTTP error: {status}",
                http_status=status,
                source=source,
            )
            failed += 1

        print("-" * 40)
        time.sleep(2)

    print("\n" + "=" * 40)
    print("ЗАГРУЗКА И ИЗВЛЕЧЕНИЕ ЗАВЕРШЕНЫ")
    print("=" * 40)
    print("Всего компаний:", total)
    print("Успешно скачано:", downloaded)
    print("Пропущено (уже в кэше):", skipped)
    print("Извлечено новых записей:", extracted_count)
    print("Ошибок:", failed)