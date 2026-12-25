import csv
import os
import time
from pathlib import Path

import argparse
from urllib.parse import quote

from src.collector.yandex import build_yandex_cards

from dotenv import load_dotenv

from src.collector.fetcher import fetch_page
from src.collector.storage import _raw_file_path, is_url_saved, log_error, save_raw_response
from src.collector.twogis import fetch_twogis_cards


def load_companies(file_path: str) -> list[dict]:
    companies = []
    seen = set()

    with open(file_path, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            row["company_id"] = (row.get("company_id") or "").strip()
            row["name"] = (row.get("name") or "").strip()
            row["city"] = (row.get("city") or "").strip()
            row["website"] = (row.get("website") or "").strip()
            uid = row["company_id"]
            if not uid or uid in seen:
                raise ValueError(f"Пустой или повторный company_id в строке {reader.line_num}: {uid!r}")
            seen.add(uid)
            companies.append(row)

    return companies


def prepare_url(website: str) -> str:
    website = website.strip()

    if not website.startswith(("http://", "https://")):
        website = "https://" + website

    return website


def process_website(company: dict) -> str:
    source = "official_website"
    company_id = company["company_id"]
    name = company["name"]
    website = company["website"]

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
        print("  [WEB] Raw-файл уже сохранён:", raw_path)
        return "raw_exists"

    print(f"  [WEB] Загружаем {url}...")
    result = fetch_page(url)
    status = result["http_status"]
    error = result["error"]

    if not error and not (result.get("raw_content") or "").strip():
        error = result["error"] = "Пустой ответ сайта"
    if status is not None and result["raw_content"] is not None:
        file_path = save_raw_response(company_id, source, result)
        print("  [WEB] Сохранён ответ:", file_path)
    elif error is None:
        error = "Fetch returned no HTTP status or response content"

    if error is None and status is not None and 200 <= status < 300:
        print("  [WEB] Успешно! Статус:", status, "| Размер HTML:", len(result["raw_content"]))
        return "raw_saved"

    print("  [WEB] Ошибка загрузки:", error if error is not None else f"HTTP {status}")
    log_error(
        company_id=company_id,
        url=url,
        error=error if error is not None else f"HTTP error: {status}",
        http_status=status,
        source=source,
    )
    return "failed"


def process_twogis(company: dict, api_key: str) -> str:
    source = "2gis"
    company_id = company["company_id"]

    query_text = " ".join(
        part for part in [company["name"].strip(), company.get("city", "").strip()] if part
    ).strip()
    cache_key_url = f"2gis://search?q={query_text}"
    if is_url_saved(company_id, cache_key_url, source=source):
        raw_path = _raw_file_path(company_id, cache_key_url, source=source)
        print("  [2GIS] Raw-файл уже сохранён:", raw_path)
        return "raw_exists"

    if not api_key:
        return "no_key"

    print("  [2GIS] Запрашиваем карточки...")
    try:
        _, raw_entry = fetch_twogis_cards(
            company_id=company_id,
            company_name=company["name"],
            city=company.get("city", ""),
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

        return "raw_saved"
    except Exception as err:
        # Текст сетевого исключения может включать URL с ключом API.
        message = f"2GIS error: {type(err).__name__}"
        print("  [2GIS] Ошибка:", message)
        log_error(
            company_id=company_id,
            url="",
            error=message,
            http_status=None,
            source=source,
        )
        return "failed"

def process_yandex(company: dict) -> str:
    source = "yandex_maps"
    cid = company["company_id"]

    query = quote(company["name"] + " фитнес", safe="")
    url = f"https://yandex.ru/maps/2/saint-petersburg/search/{query}/?lang=ru_RU"

    # Проверяем, загружали ли мы уже эту страницу
    if is_url_saved(cid, url, source=source):
        return "raw_exists"

    result = fetch_page(url)
    status = result["http_status"]
    html = result["raw_content"] or ""

    if result["error"] or status != 200:
        error = result["error"] or f"HTTP {status}"
        log_error(cid, url, error, status, source)
        print("Ошибка запроса:", status, error)
        return "failed"

    # Проверяем наличие подходящих карточек
    cards = build_yandex_cards(html)

    if not cards:
        print("Нет подходящих карточек. Ответ не сохранён.")
        return "empty"

    # Сохраняем исходную страницу
    save_raw_response(cid, source, result)

    print("Карточек в выдаче:", len(cards))

    return "raw_saved"

if __name__ == "__main__":
    load_dotenv()
    companies = load_companies("data/companies.csv")
    api_key = (os.getenv("TWOGIS_API_KEY") or "").strip()

    parser = argparse.ArgumentParser()
    parser.add_argument("--yandex", nargs="+", metavar="ID")
    args = parser.parse_args()

    if args.yandex:
        by_id = {c["company_id"]: c for c in companies}

        for cid in dict.fromkeys(args.yandex):
            if cid not in by_id:
                parser.error(f"Нет компании {cid}")

            company = by_id[cid]

            print(cid, company["name"])

            status = process_yandex(company)
            print(status)

            if status == "failed":
                raise SystemExit(1)

            if status != "raw_exists":
                time.sleep(2)

        raise SystemExit(0)

    if not api_key:
        print("Внимание: переменная окружения TWOGIS_API_KEY не задана — этап 2ГИС будет пропущен.")

    total = len(companies)
    web_ok = 0
    web_fail = 0
    gis_ok = 0
    gis_fail = 0

    print("\nСохраняем исходные ответы сайтов и 2ГИС в data/raw/:\n")

    for company in companies:
        print(f"Компания: {company['name']} ({company['company_id']})")

        web_status = process_website(company)
        print(f"  WEB статус: {web_status}")
        if web_status in ("raw_saved", "raw_exists"):
            web_ok += 1
        elif web_status == "failed":
            web_fail += 1

        gis_status = process_twogis(company, api_key)
        print(f"  2GIS статус: {gis_status}")
        if gis_status in ("raw_saved", "raw_exists"):
            gis_ok += 1
        elif gis_status == "failed":
            gis_fail += 1

        print("-" * 40)
        time.sleep(2)

    print("\n" + "=" * 40)
    print("СБОР RAW-ФАЙЛОВ ЗАВЕРШЁН")
    print("=" * 40)
    print("Всего компаний:", total)
    print("WEB raw сохранены/уже есть:", web_ok, "| Ошибок WEB:", web_fail)
    print("2GIS raw сохранены/уже есть:", gis_ok, "| Ошибок 2GIS:", gis_fail)
    print("Исходные ответы:", Path("data/raw"))
    if web_fail or gis_fail:
        raise SystemExit(1)
