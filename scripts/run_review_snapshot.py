"""№31. Проверить пакет Петербурга, сопоставить два сбора и подготовить большие выборки."""

import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from scripts.run_matching import DEFAULT_CSV, DEFAULT_GOLD, decode_jsonl, make_requests
from src.analyzer import load_gold
from src.dataset.recheck import (
    COMPARISON, FIELDS, FIRST, SECOND, _first_observation, _value, compare_rows, local_date, summarize,
)
from src.dataset.snapshots import (
    archive_run, load_dataset, prepare_dataset, publish_directory, read_json,
    stable_order, write_csv, write_json,
)
from src.dataset.spb_fitness import osm_cards
from src.matcher import build_pairs
from src.normalizer.fields import SPB, normalize_city

BASE = Path("examples/dataset")
SNAPSHOT = BASE / "spb_snapshot"
INPUTS = ("cards.json", "candidates.jsonl", "gold_available.csv", "sample.jsonl", "changes.json")
AS_OF = date(2026, 12, 24)


def check_city(cards):
    """Проверить географию до сравнения, сохранив состав архивного прогона."""
    for card in cards:
        if normalize_city(card["norm"].get("city") or "") != SPB:
            raise ValueError(f"Город карточки не подтверждён как Санкт-Петербург: {card['card_id']}")


def verify_inputs(folder, output):
    paths = {name: folder / name for name in INPUTS}
    cards, _ = load_dataset(paths["cards.json"])
    check_city(cards)
    by_url = {c["url"]: c for c in cards}
    pairs = build_pairs(cards)
    requests = decode_jsonl(paths["candidates.jsonl"].read_bytes())
    if requests != make_requests(cards, pairs):
        raise ValueError("Исходные запросы не совпали с пересчитанными парами и причинами")
    sample = decode_jsonl(paths["sample.jsonl"].read_bytes())
    if not sample or any(row not in requests for row in sample):
        raise ValueError("Контрольный запрос отсутствует в полном списке")
    gold = [r for r in load_gold(DEFAULT_GOLD) if {r["left_id"], r["right_id"]} <= by_url.keys()]
    if gold != load_gold(paths["gold_available.csv"]):
        raise ValueError("Эталон отличается от доступных исходных пар")
    corrections = read_json(paths["changes.json"])
    if any(by_url[r["url"]]["raw"]["name"] != r["new"] for r in corrections):
        raise ValueError("Исправление названия не соответствует входу")
    manifest = archive_run(SNAPSHOT, output, cards=paths["cards.json"], candidates=paths["candidates.jsonl"],
                           gold=paths["gold_available.csv"])
    for name in ("input_cards.json", "candidates.jsonl", "gold_available.csv"):
        entry = manifest["files"][name]
        entry["from"] = f"inputs.zip/{Path(entry['from']).name}"
    write_json(output / "manifest.json", manifest)
    info = {
        "status": "inputs_verified", "missing_artifacts": ["decisions.jsonl"],
        "run_status": read_json(SNAPSHOT / "summary.json")["status"],
        "model": read_json(SNAPSHOT / "summary.json")["model"],
        "cards": len(cards), "sources": dict(Counter(c["source"] for c in cards)),
        "candidate_pairs": len(pairs), "sample_pairs": len(sample), "gold_pairs": len(gold),
        "name_corrections": len(corrections),
        "dates_moscow": dict(sorted(Counter(str(local_date(c["raw"]["scraped_at"])) for c in cards).items())),
        "archive": "inputs.zip",
        "sha256": {name: sha256(path.read_bytes()).hexdigest() for name, path in paths.items()},
        "reports_sha256": {name: sha256((SNAPSHOT / name).read_bytes()).hexdigest()
                           for name in ("matcher_report.json", "summary.json", "results.txt")},
    }
    return cards, info


def freeze_inputs(folder, dest):
    """Только пять явно перечисленных файлов, без соседних файлов из каталога загрузок."""
    with TemporaryDirectory() as tmp:
        _, info = verify_inputs(folder, Path(tmp) / "checked")
    with publish_directory(dest) as target:
        with ZipFile(target / "inputs.zip", "x") as archive:
            for name in INPUTS:
                archive.writestr(ZipInfo(name), (folder / name).read_bytes(), compress_type=ZIP_DEFLATED)
        write_json(target / "manifest.json", info)


def observed_changes(old, newer, dest, *, as_of, size=25, seed=42):
    """Ретроспективная выборка только из повторно найденных URL того же источника."""
    later = {(card["source"], card["url"]): card for card in newer}
    eligible = []
    for card in stable_order(old, seed):
        second = later.get((card["source"], card["url"]))
        first = _first_observation(card)
        if not first or not second:
            continue
        stamp = second["raw"]["scraped_at"]
        if local_date(first["baseline_date"]) < local_date(stamp) <= as_of:
            eligible.append((first, second))
    if len(eligible) < size:
        raise ValueError(f"Недостаточно повторных наблюдений: {len(eligible)} из {size}")
    baseline, observations = [], []
    for first, card in eligible[:size]:
        raw = card["raw"]
        baseline.append(first)
        observations.append({
            **{k: first[k] for k in ("card_id", "source", "url")},
            "checked_at": raw["scraped_at"], "status": "available",
            "evidence": card["url"], "reason": "",
            **{k: _value(raw.get(k)) for k in FIELDS},
        })
    rows = compare_rows(baseline, observations, as_of)
    summary = summarize(rows)
    summary.update({
        "as_of": str(as_of), "eligible_recaptures": len(eligible), "seed": seed,
        "selection": "retrospective, same source and URL, later date, fixed order",
        "days_moscow": dict(Counter(str(r["days"]) for r in rows if r["field"] == "name")),
        "all_observed_fields": {
            field: dict(Counter(r["result"] for r in rows if r["field"] == field))
            for field in FIELDS
        },
    })
    with publish_directory(dest) as target:
        write_csv(target / "baseline.csv", FIRST, baseline)
        write_csv(target / "observations.csv", SECOND, observations)
        write_csv(target / "changes.csv", COMPARISON, rows)
        write_json(target / "summary.json", summary)
    return summary


def reproduce(output):
    with publish_directory(output) as target:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with ZipFile(SNAPSHOT / "inputs.zip") as archive:
                for name in INPUTS:
                    (folder / name).write_bytes(archive.read(name))
            cards, info = verify_inputs(folder, target / "spb")
            if info != read_json(SNAPSHOT / "manifest.json"):
                raise ValueError("Содержимое архива отличается от проверенного снимка")
        print("Петербург:", len(cards), "карточек,", info["candidate_pairs"], "кандидатов")
        first, _ = load_dataset(DEFAULT_CSV)
        report = observed_changes(first, cards, target / "observed", as_of=AS_OF)
        print("Повторные наблюдения:", report["selected"], "из них в окне:", report["confirmed_in_window"])
        addition = osm_cards(read_json(BASE / "spb_osm.json"))
        check_city(addition)
        combined = cards + addition
        source = target / "combined.json"
        write_json(source, combined)
        manifest = prepare_dataset(source, target / "big_data", sizes=[50, 100, 146, 500, 1000, len(cards), 2000, 3000],
                                   old_size=len(cards), minimum=3000, seed=42,
                                   initial_ids={c["card_id"] for c in cards})
        added = {c["card_id"] for c in addition}
        pending = build_pairs(combined, touching=added)
        if sorted(build_pairs(cards) + pending, key=lambda p: (p["left_id"], p["right_id"])) != build_pairs(combined):
            raise ValueError("Результат добавления отличается от полного отбора")
        within = sum(p["left_id"] in added and p["right_id"] in added for p in pending)
        manifest["selection_counts"] = {
            "initial": info["candidate_pairs"], "new_new": within, "old_new": len(pending) - within,
            "total": info["candidate_pairs"] + len(pending), "same_as_full": True,
        }
        # publish_directory переносит набор в итоговый каталог.
        manifest["input"] = "../combined.json"
        write_json(target / "big_data/manifest.json", manifest)
        print("Петербургские подвыборки:", manifest["subset_sizes"], "до цели не хватает:", manifest["shortfall"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("output/review_snapshot"))
    parser.add_argument("--freeze-inputs", type=Path, help="Сохранить архив из оригиналов команды")
    args = parser.parse_args()
    try:
        if args.freeze_inputs:
            freeze_inputs(args.freeze_inputs, args.output)
        else:
            reproduce(args.output)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
