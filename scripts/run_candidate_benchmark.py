"""№29. Сравнить отбор кандидатов с полным перебором без сети и вызовов модели."""

import argparse
import csv
import hashlib
import json
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from scripts.run_incremental import run_experiment
from scripts.run_matching import (
    DEFAULT_CSV, DEFAULT_GOLD, DEFAULT_OUTPUT, decode_jsonl, prepare_input, validate_decisions,
)
from src.analyzer import load_gold
from src.analyzer.candidate_benchmark import (
    compare_selection, group_impact, nested_samples, plot_selection, quality,
)
from src.matcher.incremental import pair_id

SNAPSHOT = Path("examples/candidate_benchmark/spb.jsonl")
DECISIONS = DEFAULT_OUTPUT / "decisions.jsonl"
PRELIMINARY = Path("tests/fixtures/gold_extended.csv")
SPB_REPORT = Path("examples/dataset/spb_snapshot/matcher_report.json")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        # У внешнего снимка может не быть ни одной непустой группы.
        fields = rows[0] if rows else (
            "rule", "key", "cards", "pairs_in_group", "action", "delta_candidates", "result_candidates",
        )
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read_cards(path):
    data = path.read_bytes()
    cards = json.loads(data) if path.suffix == ".json" else decode_jsonl(data)
    if not isinstance(cards, list) or not all(
        isinstance(c, dict) and isinstance(c.get("card_id"), str)
        and c["card_id"] and isinstance(c.get("norm"), dict) for c in cards
    ):
        raise ValueError("Нужны подготовленные карточки с уникальным строковым card_id и norm")
    return cards


def spb_precision(report, gold, pairs, metrics):
    """В архиве есть только сводка. TP и FP выводятся из полного списка ошибок."""
    counts = report["counts"]
    available = {pair_id(p) for p in pairs}
    known = {pair_id(r): r["expected_label"] for r in gold if pair_id(r) in available}
    errors = [r for r in report["errors"] if r["stage"] == "classification"]
    checked = metrics["gold_pairs"] - metrics["ambiguous"]
    accuracy = report["metrics"]["classification_accuracy"]
    if not (
        counts["candidate_pairs"] == len(pairs)
        and counts["gold_pairs"] == counts["classified_gold_pairs"] == metrics["gold_pairs"]
        and metrics["gold_selected"] == metrics["gold_pairs"]
        and accuracy["denominator"] == checked
        and accuracy["numerator"] + len(errors) == checked
        and len({pair_id(e) for e in errors}) == len(errors)
        and all(known.get(pair_id(e)) == e["expected"] != "uncertain" for e in errors)
    ):
        raise ValueError("Сводка Петербурга не согласуется с кандидатами и разметкой")
    tp = metrics["recall_den"] - sum(e["expected"] == "duplicate" for e in errors)
    fp = sum(e["actual"] == "duplicate" for e in errors)
    return dict(metrics, precision_num=tp, precision_den=tp + fp)


def measure_incremental(repeats):
    # То же разбиение и тот же полный цикл с проверкой состояния, что в №28.
    with TemporaryDirectory() as temp:
        runs = [run_experiment(DEFAULT_CSV, DECISIONS, Path(temp), 116, 9, DEFAULT_GOLD)
                for _ in range(repeats)]
    if not all(run["identical"] for run in runs):
        raise ValueError("Инкрементальная обработка расходится с полной")
    stats = []
    for mode in ("initial", "incremental", "full"):
        values = runs[0][mode]
        row = {k: values[k] for k in ("cards", "added_cards", "pairs", "new_old", "new_new",
                                      "new_decisions", "reused_decisions", "components")}
        for key in ("selection_ms", "decisions_ms", "graph_ms", "total_ms"):
            row[key] = round(median(run[mode][key] for run in runs), 3)
        stats.append({"mode": mode, **row})
    return stats


def benchmark(args):
    if args.repeats < 1:
        raise ValueError("Нужен хотя бы один повтор")
    snapshot = read_cards(args.cards)
    manual = load_gold(DEFAULT_GOLD)
    timings, scores = [], []
    for kind, cards in nested_samples(snapshot, args.sizes, args.seed, args.copies):
        row, pairs = compare_selection(cards, args.repeats)
        timings.append({"sample": kind, **row})
        print(kind, len(cards), "карточек,", len(pairs), "кандидатов", flush=True)
        if kind == "stress":
            continue
        scores.append({"sample": "snapshot", "gold": "manual", **quality(manual, cards, pairs)})
        if len(cards) == len(snapshot):
            groups = group_impact(cards, pairs)
            if args.cards.resolve() == SNAPSHOT.resolve():
                report = json.loads(SPB_REPORT.read_bytes())
                scores[-1] = spb_precision(report, manual, pairs, scores[-1])

    # Это отдельный небольшой снимок, для которого сохранены все 296 решений.
    replay, _ = prepare_input(DEFAULT_CSV)
    replay_row, selected = compare_selection(replay, args.repeats)
    timings.append({"sample": "replay", **replay_row})
    decisions = validate_decisions(decode_jsonl(DECISIONS.read_bytes()), replay, selected)
    if len(decisions) != len(selected):
        raise ValueError("Неполный набор сохранённых решений")
    for label, gold in (("manual", manual), ("AI_pending", load_gold(PRELIMINARY))):
        scores.append({"sample": "replay", "gold": label,
                       **quality(gold, replay, selected, decisions)})

    cpu = Path("/proc/cpuinfo")
    model = next((s.split(":", 1)[1].strip() for s in cpu.read_text().splitlines()
                  if s.startswith("model name")), None) if cpu.exists() else None
    incremental = measure_incremental(args.repeats)
    metadata = {
        "platform": platform.platform(), "cpu": model or platform.processor(),
        "python": platform.python_implementation() + " " + platform.python_version(),
        "snapshot_sha256": hashlib.sha256(args.cards.read_bytes()).hexdigest(),
        "real_cards": len(snapshot), "seed": args.seed, "copies": args.copies,
        "stress_sample": "Copies of real profiles with distinct IDs, including originals"
                         if args.copies > 1 else None,
        "time": "median perf_counter_ns, ms", "repeats": args.repeats,
        "peak": "tracemalloc bytes, separate run", "llm_calls": 0,
        "incremental": {"seed": 9, "old_size": 116, "identical": True},
    }
    tables = {"selection": timings, "groups": groups, "quality": scores, "incremental": incremental}
    args.output.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(args.output / f"{name}.csv", rows)
    (args.output / "environment.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plot_selection(timings, args.output / "selection.png")
    print("Результаты:", args.output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cards", type=Path, default=SNAPSHOT, help="Снимок в JSON или JSONL")
    parser.add_argument("--sizes", nargs="+", type=int, default=[50, 100, 146, 250, 500, 750])
    parser.add_argument("--seed", type=int, default=9)
    parser.add_argument("--copies", type=int, default=3, help="Множитель нагрузки, 1 отключает копии")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output", type=Path, default=Path("output/candidate_benchmark"))
    args = parser.parse_args(argv)
    try:
        benchmark(args)
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
