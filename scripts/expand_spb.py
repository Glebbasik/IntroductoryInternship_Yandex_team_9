"""Добор петербургских карточек 2ГИС по двум рубрикам.

Запуск из корня: poetry run python -m scripts.expand_spb --requests 5
--requests ограничивает количество новых обращений за запуск. Без него
сеть не используется. Повторный запуск учитывает уже сохранённые страницы.
Папки data/raw, output/fitness и файлы командной разметки только читаются.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv

from scripts.filter_fitness import TARGET, classify
from src.collector.twogis import TWOGIS_ITEMS_URL
from src.extractor.extractor import parse_raw_response
from src.matcher.cards import prepare_cards
from src.matcher.candidates import build_pairs
from src.normalizer.fields import SPB, normalize_city

BASE = Path("output/fitness/cards.json")
OUT = Path("output/spb_expanded")
CACHE = OUT / "pages"
SIZE = 10
MAX_PAGES = 5
FIELDS = "items.region_id,items.adm_div,items.rubrics,items.address,items.schedule"
GOAL = 1000


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def spb(item):
    return any(d.get("type") == "city" and normalize_city(d.get("name") or "") == SPB
               for d in item.get("adm_div") or [])


def scan(items, cities, areas, regions, rubrics):
    for item in items:
        if not spb(item):
            continue
        region = str(item.get("region_id") or "")
        if region.isdigit():
            regions[region] += 1
        for d in item["adm_div"]:
            uid = str(d.get("id") or "")
            if not uid.isdigit():
                continue
            if d.get("type") == "city" and normalize_city(d.get("name") or "") == SPB:
                cities[uid] += 1
            if d.get("type") == "district":
                areas[uid] = d.get("name") or uid
        for row in item.get("rubrics") or []:
            label = (row.get("name") or "").strip().casefold().replace("ё", "е")
            uid = str(row.get("id") or "")
            if label in TARGET and uid.isdigit():
                rubrics[label][uid] += 1


def local_metadata():
    meta = Counter(), {}, Counter(), {label: Counter() for label in sorted(TARGET)}
    for path in sorted(Path("data/raw").glob("*.json")):
        try:
            raw = read(path)
            if raw.get("source") != "2gis" or raw.get("error"):
                continue
            data = raw.get("json_data") or json.loads(raw["raw_content"])
            scan(data["result"].get("items", []), *meta)
        except (ValueError, KeyError, TypeError, AttributeError):
            print("Пропущен некорректный файл:", path.name)
    return meta


class Stop(Exception):
    pass


class Client:
    def __init__(self, budget):
        self.budget = budget
        self.calls = 0

    def get(self, params):
        if self.calls >= self.budget:
            return None
        key = os.getenv("TWOGIS_API_KEY", "").strip()
        if not key:
            raise Stop("В .env нет TWOGIS_API_KEY.")
        if self.calls:
            time.sleep(1)
        self.calls += 1
        try:
            response = requests.get(TWOGIS_ITEMS_URL, params={**params, "key": key},
                                    timeout=25, allow_redirects=False)
        except requests.RequestException as exc:
            raise Stop(f"Сетевая ошибка: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise Stop(f"HTTP {response.status_code}. Проверь доступ и остаток запросов.")
        try:
            data = json.loads(response.text.replace(key, "[REDACTED]"))
            code = int(data.get("meta", {}).get("code", 200))
            if code != 200:
                raise Stop(f"Код 2ГИС: {code}.")
            total = int(data["result"]["total"])
            items = data["result"].get("items", [])
            if total < 0 or not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
                raise ValueError
            if total and not items:
                raise Stop("Пустой ответ при ненулевом total. Страница не сохранена.")
            return {"total": total, "items": items}
        except (KeyError, ValueError, TypeError, AttributeError):
            raise Stop("Неожиданный формат ответа 2ГИС.") from None


def most(counts):
    return counts.most_common(1)[0][0]


def discover(client):
    meta = local_metadata()
    cities, areas, regions, rubrics = meta
    seed = OUT / "metadata.json"
    if seed.exists():
        scan(read(seed)["items"], *meta)
    if not regions or not cities or not all(rubrics.values()):
        data = client.get({"q": "фитнес-клубы Санкт-Петербург", "type": "branch",
                           "fields": FIELDS, "page_size": SIZE, "locale": "ru_RU"})
        if data:
            scan(data["items"], *meta)
            if regions and cities:
                write(seed, data)
    print("Рубрики:", {k: most(v) if v else None for k, v in rubrics.items()})
    print("Районов с ID:", len(areas))
    if not cities or not regions or not all(rubrics.values()):
        raise Stop("Недостаточно данных для поиска. Проверь ID города, региона и рубрик.")
    return most(cities), most(regions), areas, ",".join(most(v) for v in rubrics.values())


def add_page(page, path, cards, stats):
    items = page["items"]
    selected = []
    for item in items:
        if item.get("type") != "branch" or not spb(item):
            stats["другой город или тип"] += 1
        elif not item.get("id") or not item.get("name"):
            stats["нет ID или имени"] += 1
        else:
            selected.append(item)
    if not selected:
        return
    raw = {"company_id": "spb_" + page["area"], "source": "2gis",
           "http_status": 200, "fetched_at": page["fetched_at"], "url": page["url"],
           "raw_content": json.dumps({"result": {"items": selected}}, ensure_ascii=False)}
    for obj in parse_raw_response(raw, file_path=path):
        if obj.url in cards:
            stats["повтор URL"] += 1
            continue
        row = asdict(obj)
        row["scraped_at"] = obj.scraped_at.isoformat()
        prepared, _ = prepare_cards([row])
        if not prepared or prepared[0]["norm"]["city"] != SPB:
            stats["город или нормализация"] += 1
        elif classify(prepared[0]) != "keep":
            stats["рубрики"] += 1
        elif not prepared[0]["norm"]["address"] or "multiple_addresses" in prepared[0]["flags"]:
            stats["нет однозначного адреса"] += 1
        else:
            cards[obj.url] = prepared[0]


def run(client, cards, stats, goal):
    city, region, areas, rubrics = discover(client)
    common = {"type": "branch", "region_id": region, "rubric_id": rubrics,
              "fields": FIELDS, "page_size": SIZE, "locale": "ru_RU"}
    # Городская страница даёт оценку размера выборки. Далее ищем по районам.
    scopes = [("city", "Санкт-Петербург")] + sorted(areas.items(), key=lambda x: x[1])
    print("Поиск по рубрикам. Регион:", region, "| ID города:", city)
    for area, name in scopes:
        if len(cards) >= goal:
            return "Цель достигнута."
        for number in range(1, MAX_PAGES + 1):
            params = {**common, "page": number}
            params["city_id" if area == "city" else "district_id"] = city if area == "city" else area
            path = CACHE / f"{region}_{city}_{rubrics.replace(',', '-')}_{area}_{number}.json"
            if path.exists():
                result = read(path)
            else:
                result = client.get(params)
                if result is None:
                    return "Лимит текущего запуска исчерпан."
                if result["items"] and not any(i.get("rubrics") for i in result["items"]):
                    raise Stop("В ответе нет рубрик. Страница не сохранена.")
                result.update(area=area, url="2gis://rubrics?" + urlencode(params),
                              fetched_at=datetime.now(timezone.utc).isoformat())
                write(path, result)
                before = len(cards)
                add_page(result, path, cards, stats)
                print(f"{name}, стр. {number}: +{len(cards)-before}, в выборке {len(cards)}", flush=True)
                if len(cards) >= goal:
                    return "Цель достигнута."
            if area == "city" and number == 1:
                print("По городу 2ГИС сообщает всего по этим рубрикам:", result["total"])
            if area == "city" and areas and result["total"] > SIZE * MAX_PAGES:
                break  # Остальные запросы направляем в отдельные районы.
            if number * SIZE >= result["total"]:
                break
        if not areas:
            print("В RAW нет ID районов. Обработана только городская выдача.")
    return "Доступные страницы по найденным территориям обработаны."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=0, help="Сколько новых запросов разрешить")
    parser.add_argument("--goal", type=int, default=GOAL, help="Желаемый объём подготовленных карточек")
    parser.add_argument("--base", type=Path, default=BASE, help="Подготовленные карточки для добора")
    args = parser.parse_args()
    if args.goal < 1:
        parser.error("Целевой объём должен быть положительным.")
    if args.requests < 0:
        parser.error("Лимит должен быть неотрицательным.")
    if not args.base.exists():
        parser.error(f"Нет {args.base}. Сначала подготовь начальную выборку.")
    load_dotenv()
    base = read(args.base)
    cards = {c["url"]: c for c in base}
    if not cards or len(cards) != len(base) or any(c["card_id"] != c["url"] for c in base):
        parser.error("Ожидались непустые карточки с уникальными URL в card_id.")
    stats = Counter()
    client = Client(args.requests)
    CACHE.mkdir(parents=True, exist_ok=True)
    original = set(cards)
    pages = [(read(path), path) for path in CACHE.glob("*.json")]
    for page, path in sorted(pages, key=lambda pair: (pair[0]["fetched_at"], pair[1])):
        add_page(page, path, cards, stats)
    cached_count = len(cards)
    print("База:", len(base), "| С учётом кэша:", cached_count)
    error = False
    try:
        if len(cards) < args.goal and args.requests:
            print(run(client, cards, stats, args.goal))
        elif not args.requests:
            print("Офлайн. Для добора укажи --requests 5.")
    except Stop as exc:
        error = True
        print("Сбор прерван:", exc)
    added = [cards[url] for url in sorted(cards) if url not in original]
    final = base + added
    write(OUT / "cards.json", final)
    write(OUT / "added.json", added)
    gold = Path("tests/fixtures/gold.csv")
    if gold.exists():
        with gold.open(encoding="utf-8-sig", newline="") as src:
            reader = csv.DictReader(src)
            fields = reader.fieldnames
            rows = list(reader)
        available = [r for r in rows if {r["left_id"], r["right_id"]} <= cards.keys()]
        with (OUT / "gold_available.csv").open("w", encoding="utf-8", newline="") as dst:
            writer = csv.DictWriter(dst, fieldnames=fields)
            writer.writeheader()
            writer.writerows(available)
        print(f"Эталонных пар с обеими карточками: {len(available)} из {len(rows)}")
    print("Запросов за запуск:", client.calls)
    print("Добавлено за запуск:", len(cards) - cached_count)
    print("Всего добавлено к базе:", len(added))
    print("Всего карточек:", len(final), "| Осталось до цели:", max(args.goal - len(final), 0))
    print("По источникам:", dict(Counter(c["source"] for c in final)))
    print("Отсеяно по всем сохранённым страницам:", dict(stats))
    print("Пар для модели:", len(build_pairs(final)))
    print("Файл:", OUT / "cards.json")
    if error:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
