"""Сравнить добавление порции и полный пересчёт на одних сохранённых решениях."""

import argparse
import json
from collections import Counter
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter

from scripts.run_matching import (
    DEFAULT_CSV, DEFAULT_GOLD, DEFAULT_OUTPUT, adapt_replay_ids, build_review,
    decode_jsonl, prepare_input, same_file, validate_decisions,
)
from src.analyzer import load_gold
from src.dataset.snapshots import load_dataset
from src.matcher.incremental import pair_id, update_state


def save(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def _records(field, rows):
    if field == "components":
        rows = [sorted(group["card_ids"]) for group in rows]
    # У одной пары может быть несколько причин для ручной проверки.
    return Counter(json.dumps(row, ensure_ascii=False, sort_keys=True) for row in rows)


def compare_states(incremental, full):
    """Сравнить содержимое без привязки к порядку строк и номерам групп."""
    differences = {}
    for field in sorted(incremental.keys() | full.keys()):
        if incremental.get(field) == full.get(field):
            continue
        actual = _records(field, incremental.get(field, []))
        expected = _records(field, full.get(field, []))
        if actual != expected:
            differences[field] = {
                "only_incremental": [json.loads(s) for s in (actual - expected).elements()],
                "only_full": [json.loads(s) for s in (expected - actual).elements()],
            }
    return differences


def calculate(previous, portion, replay, gold):
    started = perf_counter()
    state, stats = update_state(previous, portion, replay)
    urls = {card["url"] for card in state["cards"]}
    available = [row for row in gold if row["left_id"] in urls and row["right_id"] in urls]
    state["review"], state["unverified"] = build_review(
        state["cards"], state["pairs"], state["decisions"], state["graph_review"], available,
    )
    stats["review_pairs"] = len({pair_id(row) for row in state["review"]})
    stats["total_ms"] = round((perf_counter() - started) * 1000, 3)
    return state, stats


def run_experiment(csv_path, decisions_path, output, old_size, seed, gold_path=None, *, prepared=False):
    # При ошибке в файле ответов оставляем предыдущий результат целиком.
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        result = _compare_batches(csv_path, decisions_path, folder, old_size, seed, gold_path, prepared=prepared)
        paths = list(folder.iterdir())
        for source in (csv_path, decisions_path, gold_path):
            if source and any(same_file(source, output / path.name) for path in paths):
                raise ValueError(f"Выходной путь совпал с входным файлом: {source}")
        for path in paths:
            path.replace(output / path.name)
    return result


def _compare_batches(csv_path, decisions_path, output, old_size, seed, gold_path, *, prepared):
    cards, _ = load_dataset(csv_path) if prepared else prepare_input(csv_path)
    if not 0 < old_size < len(cards):
        raise ValueError(f"Размер старой порции должен быть от 1 до {len(cards) - 1}")
    gold = load_gold(gold_path, (c["url"] for c in cards)) if gold_path else []
    rows = decode_jsonl(decisions_path.read_bytes())
    if prepared:
        if not all(isinstance(row[name], str) for row in rows for name in ("left_id", "right_id")):
            raise ValueError("Для --cards файл решений должен использовать URL в качестве ID")
    else:
        rows, _ = adapt_replay_ids(rows, csv_path)
    answers = {}
    for row in rows:
        key = pair_id(row)
        if key in answers:
            raise ValueError(f"Повтор решения для пары: {key}")
        answers[key] = row

    def replay(current, pending):
        try:
            rows = [answers[pair_id(pair)] for pair in pending]
        except KeyError as exc:
            raise ValueError(f"Для пары {exc} нет ответа в {decisions_path}") from exc
        return validate_decisions(rows, current, pending)

    order = cards.copy()
    if not prepared:
        Random(seed).shuffle(order)
    batch = order[old_size:]
    old, initial = calculate(None, order[:old_size], replay, gold)
    save(output / "old.json", old)
    save(output / "batch.json", batch)

    previous = json.loads((output / "old.json").read_text(encoding="utf-8"))
    incoming = json.loads((output / "batch.json").read_text(encoding="utf-8"))
    updated, addition = calculate(previous, incoming, replay, gold)
    full, control = calculate(None, cards, replay, gold)
    extra = answers.keys() - {pair_id(p) for p in full["pairs"]}
    if extra:
        raise ValueError(f"Есть ответы вне текущего снимка, например {min(extra)}")
    differences = compare_states(updated, full)
    result = {
        "csv": str(csv_path) if not prepared else None,
        "cards": str(csv_path) if prepared else None,
        "decisions": str(decisions_path), "seed": seed if not prepared else None,
        "gold": str(gold_path) if gold_path else None,
        "old_size": old_size, "batch_size": len(batch),
        "initial": initial, "incremental": addition, "full": control,
        "identical": not differences, "differences": differences,
    }
    save(output / "incremental.json", updated)
    save(output / "full.json", full)
    save(output / "comparison.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    inputs.add_argument("--cards", type=Path, help="Готовый cards.json. Порядок строк задаёт порции.")
    parser.add_argument("--decisions", type=Path, default=DEFAULT_OUTPUT / "decisions.jsonl")
    parser.add_argument("--old-size", type=int, default=116)
    parser.add_argument("--seed", type=int, default=9)
    parser.add_argument("--output", type=Path, default=Path("output/incremental"))
    parser.add_argument("--gold", type=Path, help="Эталон для очереди ручной проверки")
    args = parser.parse_args(argv)
    if args.cards and args.cards.suffix.lower() != ".json":
        parser.error("--cards принимает JSON со стабильными URL-ID")
    gold = args.gold or (DEFAULT_GOLD if not args.cards and args.csv == DEFAULT_CSV else None)
    try:
        result = run_experiment(
            args.cards or args.csv, args.decisions, args.output, args.old_size, args.seed, gold,
            prepared=args.cards is not None,
        )
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    stats = result["incremental"]
    print(f"Карточки: {result['old_size']} + {result['batch_size']} = {stats['cards']}")
    print(f"Новая — старая: {stats['new_old']}, новая — новая: {stats['new_new']}")
    print(f"Решения: повторно использовано {stats['reused_decisions']}, новых {stats['new_decisions']}")
    print(f"Добавление: {stats['total_ms']} мс, из них граф: {stats['graph_ms']} мс")
    print(f"Полный пересчёт: {result['full']['total_ms']} мс. Отчёт: {args.output / 'comparison.json'}")
    if not result["identical"]:
        print("Различия:", ", ".join(result["differences"]))
        return 1
    print("Состав групп, пары, решения, связи, запреты и очереди проверки совпали.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
