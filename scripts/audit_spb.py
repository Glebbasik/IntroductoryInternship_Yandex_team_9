"""Проверка выборки до запуска Ollama. Запуск из корня: poetry run python -m scripts.audit_spb"""
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from scripts.filter_fitness import categories, classify
from scripts.run_candidates import CONTROL_PAIRS
from src.matcher.candidates import build_pairs
from src.normalizer.domain import normalize_own_domain
from src.normalizer.fields import SPB

ROOT = Path("output/spb_expanded")
GOLD = Path("tests/fixtures/gold.csv")
YANDEX = {"фитнес-клуб", "спортивный, тренажерный зал", "тренажерный зал", "фитнес-центр"}
ERROR_PAGE = re.compile(r"\b(404|403|502|503|captcha|access denied|доступ закрыт|"
                        r"сайт заблокирован|страница не найдена|домен продается)\b", re.I)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def inspect(card):
    norm, raw = card["norm"], card["raw"]
    flags = set(card.get("flags", []))
    src = card["source"]
    issues = []
    if not norm.get("name"):
        issues.append("нет названия")
    if norm.get("city") != SPB:
        issues.append("город не подтверждён")
    if not norm.get("address"):
        issues.append("нет адреса")
    elif "multiple_addresses" in flags or "|" in norm["address"]:
        issues.append("несколько адресов")
    if flags & {"domain_conflict", "conflicting_domains"}:
        issues.append("конфликт доменов")
    if src == "2gis":
        if classify(card) != "keep":
            issues.append("проверить рубрики")
        if raw.get("own_domain") and not norm.get("own_domain"):
            issues.append("домен остался в raw для модели")
    if src == "yandex_maps" and not categories(card) & YANDEX:
        issues.append("проверить рубрики Яндекса")
    if src == "official_website":
        if ERROR_PAGE.search(norm.get("name") or ""):
            issues.append("возможная страница ошибки")
        domain = norm.get("own_domain")
        if not domain or normalize_own_domain(card["url"]) != domain:
            issues.append("проверить домен сайта")
    return issues


def audit_gold(ids, keys):
    with GOLD.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    archived = {}
    for kind in ("other", "review"):
        path = Path("output/fitness") / (kind + ".json")
        if path.exists():
            for card in read(path):
                archived[card["url"]] = kind + " / " + str(card["norm"]["name"])[:65]
    available, hit = Counter(), Counter()
    print("\nЭталонные пары")
    for row in rows:
        key = frozenset([row["left_id"], row["right_id"]])
        label = row["expected_label"]
        if key - ids:
            for url in sorted(key - ids):
                print("Нет карточки |", label, "|", url, "|", archived.get(url, "нет в other/review"))
            continue
        available[label] += 1
        if key in keys:
            hit[label] += 1
        else:
            print("Обе карточки есть, пара не отобрана |", label, "|", *sorted(key))
    print("Всего / доступны / отобраны:", len(rows), sum(available.values()), sum(hit.values()))
    for label, count in Counter(r["expected_label"] for r in rows).items():
        print(f"  {label}: {count} / {available[label]} / {hit[label]}")
    absent = [name for name, pair in CONTROL_PAIRS.items() if frozenset(pair) not in keys]
    print("Для --classify sample не хватает:", ", ".join(absent) or "все пары есть")


def main():
    cards = read(ROOT / "cards.json")
    ids = {card["card_id"] for card in cards}
    if not cards or len(ids) != len(cards) or any(
        not card["url"] or card["card_id"] != card["url"] for card in cards
    ):
        raise SystemExit("Проверь уникальность и заполнение URL и card_id.")
    pairs = build_pairs(cards)
    keys = {frozenset((p["left_id"], p["right_id"])) for p in pairs}
    degree = Counter(uid for key in keys for uid in key)
    print("Карточек:", len(cards), "| Пар:", len(keys), "| Без пар:", len(ids - degree.keys()))
    counts = defaultdict(Counter)
    review = []
    for c in cards:
        uid, src = c["card_id"], c["source"]
        tags = inspect(c)
        counts[src]["всего"] += 1
        counts[src].update(tags)
        if uid not in degree:
            counts[src]["без пар"] += 1
        if tags:
            review.append({"source": src, "url": uid, "name": c["norm"]["name"],
                           "address": c["norm"]["address"], "services": c["raw"].get("services"),
                           "checks": tags, "pairs": degree[uid]})
    for src, summary in sorted(counts.items()):
        print(src, dict(summary))
    print("Рубрики Яндекса (10 самых частых):", Counter(
        s for c in cards if c["source"] == "yandex_maps" for s in categories(c)
    ).most_common(10))
    print("Сайты с наибольшим числом пар:")
    sites = [c for c in cards if c["source"] == "official_website"]
    for c in sorted(sites, key=lambda x: -degree[x["url"]])[:5]:
        print(degree[c["url"]], "|", c["url"], "|", (c["norm"]["name"] or "")[:70])
    audit_gold(ids, keys)
    path = ROOT / "audit_review.json"
    path.write_text(json.dumps(sorted(review, key=lambda r: -r["pairs"]), ensure_ascii=False,
                               indent=2) + "\n", encoding="utf-8")
    print("\nДля ручной проверки:", len(review), "|", path)
    print("Карточки и эталонная разметка не изменены.")


if __name__ == "__main__":
    main()
