"""Локальная подготовка копии для прогона. Из корня: poetry run python -m scripts.prepare_spb_run"""
import csv
import json
import re
from collections import Counter
from pathlib import Path

from scripts.audit_spb import YANDEX
from scripts.filter_fitness import categories
from scripts.run_candidates import CONTROL_PAIRS, write_pairs
from src.analyzer.evaluate import load_gold
from src.extractor.extractor import extract_from_html
from src.matcher.candidates import build_pairs
from src.normalizer.domain import normalize_own_domain
from src.normalizer.fields import normalize_name

BASE = Path("output/spb_expanded")
OUT = Path("output/spb_run")
RAW = Path("data/raw")
HOST = "fitroom.ru"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def garbled(text):
    return len(re.findall(r"[∏∫∞Ωωµ∑∂π¬‚√]|[–—][^\sа-яёa-z0-9]", text or "", re.I)) >= 3


def restore_title(card, company):
    # В norm уже потеряны регистр и типы тире. Восстанавливаем только из исходного HTML.
    name = Path(card["raw"].get("raw_file") or "").name
    paths = sorted(RAW.glob("*.json"), key=lambda f: (f.name != name, f.name))
    for path in paths:
        try:
            page = read(path)
        except (ValueError, OSError):
            continue
        if not isinstance(page, dict) or page.get("source") != "official_website":
            continue
        url = page.get("final_url") or page.get("url")
        if url != card["url"] or page.get("error"):
            continue
        html = page.get("raw_content")
        if not isinstance(html, str) or not html:
            continue
        try:
            decoded = html.encode("mac_roman").decode("utf-8")
        except UnicodeError:
            continue
        title = extract_from_html(decoded, url, fallback_name=company["name"])["название"]
        if title and not garbled(title) and re.search("[а-яё]", title, re.I):
            return title, "HTML, Mac Roman → UTF-8"
    return company["name"], "название из companies.csv по совпадению домена"


def main():
    cards = read(BASE / "cards.json")
    ids = {c["card_id"] for c in cards}
    if not cards or len(ids) != len(cards) or any(c["url"] != c["card_id"] for c in cards):
        raise SystemExit("Проверь уникальность и формат card_id.")
    before = build_pairs(cards)
    with Path("data/companies.csv").open(encoding="utf-8-sig", newline="") as file:
        refs = [r for r in csv.DictReader(file) if normalize_own_domain(r["website"]) == HOST
                and r["name"].strip()]
    changes = []
    print("Яндекс | рубрики вне списка проверки")
    for c in cards:
        raw = c["raw"]
        if c["source"] == "yandex_maps" and not categories(c) & YANDEX:
            print(raw.get("name"), "|", raw.get("services"), "|", raw.get("address"), "|", c["url"])
        if c["source"] != "official_website":
            continue
        if normalize_own_domain(c["url"]) != HOST:
            continue
        old = raw.get("name") or ""
        if not (garbled(old) or garbled(c["norm"].get("name"))):
            print("FitRoom | признаков сбоя кодировки не найдено:", old[:110])
            continue
        if len(refs) != 1:
            raise SystemExit("Нужна единственная строка fitroom.ru в companies.csv. Копия не создана.")
        title, origin = restore_title(c, refs[0])
        changes.append(dict(url=c["url"], old=old, new=title, origin=origin))
        raw["name"] = title
        c["norm"]["name"] = normalize_name(title)
        print("FitRoom |", origin, "|", title[:160])
        for field in ("address", "city", "services"):
            if garbled(str(raw.get(field) or "")):
                print("FitRoom | проверь кодировку поля", field)
    pairs = build_pairs(cards)
    keys = {frozenset((p["left_id"], p["right_id"])) for p in pairs}
    gold = load_gold("tests/fixtures/gold.csv")
    available = [r for r in gold if {r["left_id"], r["right_id"]} <= ids]
    if not available:
        raise SystemExit("Нет доступных эталонных пар.")
    selected = [r for r in available if frozenset((r["left_id"], r["right_id"])) in keys]
    print("Карточек:", len(cards), "| Изменено названий:", len(changes))
    print("Пар до и после:", len(before), "→", len(pairs))
    print("Эталонных пар всего / доступны / отобраны:", len(gold), len(available), len(selected))
    print("Отобраны по классам:", dict(Counter(r["expected_label"] for r in selected)))
    print("Нет в sample:", [n for n, pair in CONTROL_PAIRS.items() if frozenset(pair) not in keys])
    OUT.mkdir(exist_ok=True, parents=True)
    for filename, rows in [("cards.json", cards), ("changes.json", changes)]:
        (OUT / filename).write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
    with (OUT / "gold_available.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(available[0]))
        writer.writeheader()
        writer.writerows(available)
    write_pairs(cards, pairs, OUT)
    print("Копия, журнал изменений и кандидаты:", OUT)


if __name__ == "__main__":
    main()
