"""Постраничный сбор организаций 2ГИС в data/raw.

Из корня проекта запустите poetry run python -m scripts.run_2gis c34.
Для нескольких компаний можно перечислить ID через пробел.
Одна страница хранится в одном файле, старый кэш по 5 записей не меняется.
"""

import json
import os
import sys
import time

import requests
from dotenv import load_dotenv

from scripts.run_fetch import load_companies
from src.collector.fetcher import TWOGIS_FIELDS, TWOGIS_ITEMS_URL, fetch_twogis_page
from src.collector.storage import _raw_file_path, is_url_saved, save_raw_response

# Размер страницы входит в ключ кэша. При его изменении сбор начнётся заново.
SIZE = 10
LIMIT = 5


def collect(company: dict, key: str) -> None:
    cid = company["company_id"]
    query = f"{company['name']} {company['city']}"
    ids = set()
    count = 0

    for page in range(1, LIMIT + 1):
        url = f"2gis://branches?q={query}&page={page}&page_size={SIZE}"
        cached = is_url_saved(cid, url, "2gis")
        if cached:
            path = _raw_file_path(cid, url, "2gis")
            text = json.loads(path.read_text(encoding="utf-8"))["raw_content"]
        else:
            params = {
                "q": query,
                "type": "branch",
                "page": page,
                "page_size": SIZE,
                "fields": TWOGIS_FIELDS,
            }
            try:
                status, text = fetch_twogis_page(params, api_key=key, timeout=20)
            except requests.RequestException as exc:
                raise SystemExit(f"Ошибка сети: {type(exc).__name__}") from None
            if status != 200:
                raise SystemExit(f"{cid}, страница {page}: HTTP {status}")

        try:
            data = json.loads(text)
            code = data.get("meta", {}).get("code", 200)
            if code != 200:
                raise SystemExit(
                    f"{cid}, страница {page}: код 2ГИС {code!s}"
                    if isinstance(code, int)
                    else "Ошибка 2ГИС"
                )

            result = data["result"]
            total = int(result["total"])
            items = result.get("items", []) if total == 0 else result["items"]
            if (
                total < 0
                or not isinstance(items, list)
                or not all(isinstance(x, dict) for x in items)
            ):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            raise SystemExit(f"{cid}: некорректный ответ, страница {page}") from None

        if total == 0:
            print(cid, "нет результатов")
            return
        if not items and count < total:
            raise SystemExit(f"{cid}: пустая страница до конца выдачи")

        if not cached:
            save_raw_response(
                cid,
                "2gis",
                {
                    "url": url,
                    "final_url": TWOGIS_ITEMS_URL,
                    "http_status": 200,
                    "raw_content": text,
                    "json_data": data,
                },
            )

        # Для сравнения с total считаем все строки выдачи, включая повторы.
        # Уникальные ID нужны только для итоговой статистики.
        ids.update(str(x["id"]) for x in items if x.get("id"))
        count += len(items)
        print(cid, "страница", page, "кэш" if cached else "API", f"{count}/{total}")
        if count >= total:
            break
        if not cached:
            time.sleep(1)

    print(company["name"], "уникальных ID:", len(ids))
    if count < total:
        print("Осталось за лимитом страниц:", total - count)


if __name__ == "__main__":
    load_dotenv()
    key = os.getenv("TWOGIS_API_KEY", "").strip()
    if not key:
        raise SystemExit("Нет TWOGIS_API_KEY")
    companies = {c["company_id"]: c for c in load_companies("data/companies.csv")}
    for index, cid in enumerate(dict.fromkeys(sys.argv[1:] or ["c34"])):
        if index:
            time.sleep(1)
        if cid not in companies:
            raise SystemExit(f"Нет компании {cid}")
        collect(companies[cid], key)
