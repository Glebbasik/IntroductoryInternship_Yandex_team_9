"""Сохранить прогон, подготовить выборки и сверить повторные наблюдения."""

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

from scripts.prepare_cards import read_db
from scripts.run_matching import prepare_input
from src.dataset.recheck import MOSCOW, compare, local_date, plan
from src.dataset.snapshots import archive_run, prepare_dataset, publish_directory, write_csv, write_json
from src.matcher.cards import CSV_FIELDS


def export_db(output, comparison):
    rows = read_db()
    if not rows:
        raise ValueError("В company_cards нет строк для экспорта")
    columns = list(CSV_FIELDS.values())
    projected = [
        {field: row[field].isoformat() if field == "scraped_at" else row[field] for field in columns}
        for row in rows
    ]
    with publish_directory(output) as dest:
        path = dest / "cards.csv"
        write_csv(path, columns, projected)
        cards, issues = prepare_input(path)
        manifest = {"db_rows": len(rows), "prepared_cards": len(cards), "issues": len(issues)}
        if comparison:
            expected, _ = prepare_input(comparison)

            def comparable(records):
                return {
                    c["card_id"]: {
                        "raw": {field: local_date(c["raw"][field]).isoformat()
                                if field == "scraped_at" and c["raw"].get(field)
                                else c["raw"].get(field) or "" for field in columns},
                        "norm": c["norm"], "query_ids": sorted(c["query_ids"]),
                        "flags": sorted(c["flags"]),
                    }
                    for c in records
                }

            actual, other = comparable(cards), comparable(expected)
            manifest["comparison"] = {
                "csv": str(comparison),
                "only_export": sorted(actual.keys() - other.keys()),
                "only_csv": sorted(other.keys() - actual.keys()),
                "changed": sorted(key for key in actual.keys() & other.keys() if actual[key] != other[key]),
            }
            c = manifest["comparison"]
            c["equal"] = not (c["only_export"] or c["only_csv"] or c["changed"])
        write_json(dest / "manifest.json", manifest)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    freeze = commands.add_parser("archive-run")
    freeze.add_argument("--reports", required=True, type=Path)
    for key in ("cards", "candidates", "decisions", "gold"):
        freeze.add_argument("--" + key, type=Path)

    dataset = commands.add_parser("prepare")
    dataset.add_argument("--input", required=True, type=Path, help="CSV, подготовленный cards.json или cards.jsonl")
    dataset.add_argument("--seed", default=42, type=int)
    dataset.add_argument("--sizes", default=[100, 500, 1007, 2000, 3000], type=int, nargs="+")
    dataset.add_argument("--old-size", type=int)
    dataset.add_argument("--minimum", default=3000, type=int, help="Рабочий ориентир для Big Data")

    recheck = commands.add_parser("plan-recheck")
    recheck.add_argument("--input", required=True, type=Path)
    recheck.add_argument("--size", default=25, type=int)
    recheck.add_argument("--seed", default=42, type=int)

    changes = commands.add_parser("compare-recheck")
    changes.add_argument("--baseline", required=True, type=Path)
    changes.add_argument("--observations", required=True, type=Path)

    db = commands.add_parser("export-db")
    db.add_argument("--compare-csv", type=Path, help="CSV, полученный из того же снимка")

    for command in commands.choices.values():
        command.add_argument("--output", required=True, type=Path, help="Новый выходной каталог")
    for command in (recheck, changes):
        command.add_argument("--as-of", type=local_date, default=datetime.now(MOSCOW).date())

    args = parser.parse_args(argv)
    try:
        match args.command:
            case "archive-run":
                result = archive_run(args.reports, args.output, cards=args.cards, candidates=args.candidates,
                                     decisions=args.decisions, gold=args.gold)
            case "prepare":
                result = prepare_dataset(args.input, args.output, seed=args.seed, sizes=args.sizes,
                                         old_size=args.old_size, minimum=args.minimum)
            case "plan-recheck":
                result = plan(args.input, args.output, size=args.size, seed=args.seed, as_of=args.as_of)
            case "compare-recheck":
                result = compare(args.baseline, args.observations, args.output, as_of=args.as_of)
            case "export-db":
                result = export_db(args.output, args.compare_csv)
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, csv.Error) as exc:
        parser.error(str(exc))

    print(f"Результаты: {args.output}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "export-db" and not result.get("comparison", {}).get("equal", True):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
