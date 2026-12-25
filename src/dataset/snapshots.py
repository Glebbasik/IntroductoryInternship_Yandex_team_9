"""Воспроизводимые наборы карточек и архивирование артефактов прогона."""

import csv
import json
import re
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from scripts.run_matching import decode_jsonl, pair_key, prepare_input, validate_decisions

REPORTS = ("summary.json", "matcher_report.json", "results.txt")
RUN_FILES = {
    "cards": "input_cards.json", "candidates": "candidates.jsonl",
    "decisions": "decisions.jsonl", "gold": "gold_available.csv",
}
INPUTS = {"cards", "candidates"}
REQUIRED = INPUTS | {"decisions"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


@contextmanager
def publish_directory(target):
    """Публиковать полный результат в новом каталоге."""
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Укажите новый каталог: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".dataset-", dir=target.parent) as temp:
        stage = Path(temp) / "snapshot"
        stage.mkdir()
        yield stage
        stage.rename(target)


def validate_cards(cards):
    if not isinstance(cards, list):
        raise ValueError("Ожидается JSON-массив подготовленных карточек")
    ids = set()
    for card in cards:
        uid = card["card_id"]
        if not isinstance(uid, str) or not uid.strip() or uid != card["url"] or uid in ids:
            raise ValueError(f"Ожидался уникальный URL в card_id: {uid!r}")
        if not isinstance(card["raw"], dict) or not isinstance(card["norm"], dict):
            raise ValueError(f"Нет raw или norm у {uid}")
        ids.add(uid)
    return cards


def source_counts(cards):
    return dict(sorted(Counter(card.get("source") or "unknown" for card in cards).items()))


def stable_order(cards, seed):
    def key(card):
        uid = card["card_id"]
        return sha256(f"{seed}\n{uid}".encode()).digest(), uid

    return sorted(cards, key=key)


def load_dataset(path):
    if path.suffix.lower() == ".csv":
        return prepare_input(path)
    if path.suffix.lower() == ".jsonl":
        return validate_cards(decode_jsonl(path.read_bytes())), []
    if path.suffix.lower() != ".json":
        raise ValueError("Ожидается CSV, cards.json или cards.jsonl")
    return validate_cards(read_json(path)), []


def prepare_dataset(source, output, *, seed, sizes, old_size, minimum, initial_ids=None):
    cards, issues = load_dataset(source)
    ordered = stable_order(validate_cards(cards), seed)
    size = len(ordered)
    if not size:
        raise ValueError("В наборе нет подготовленных карточек")
    split = "deterministic simulated split, no chronological claim"
    if initial_ids is not None:
        initial_ids = set(initial_ids)
        if not initial_ids <= {card["card_id"] for card in ordered}:
            raise ValueError("Исходная порция содержит неизвестные ID")
        if old_size is not None and old_size != len(initial_ids):
            raise ValueError("Размер исходной порции не совпадает с числом ID")
        old_size = len(initial_ids)
        # Стабильная сортировка сохраняет порядок по seed внутри обеих порций.
        ordered.sort(key=lambda card: card["card_id"] not in initial_ids)
        split = "original snapshot followed by additional sources, stable order within each"
    if old_size is None:
        old_size = min(size - 1, max(1, size * 4 // 5)) if size > 1 else 0
    if not 0 <= old_size < size or (not old_size and size > 1):
        raise ValueError(f"Размер старой порции должен быть от 1 до {size - 1}")
    if minimum < 1 or any(n < 1 for n in sizes):
        raise ValueError("Минимум и размеры подвыборок должны быть положительными")
    available = [n for n in sorted(set(sizes)) if n <= size]
    info = {
        "input": str(source), "input_sha256": sha256(source.read_bytes()).hexdigest(),
        "prepared_cards": size, "sources": source_counts(cards), "required_for_big_data": minimum,
        "target_met": size >= minimum, "shortfall": max(0, minimum - size),
        "selection": "SHA-256 of seed + newline + card_id, then card_id",
        "seed": seed, "subset_sizes": available,
        "unavailable_sizes": sorted({n for n in sizes if n > size}),
        "old_size": old_size, "new_size": size - old_size,
        "split": split,
        "preparation_issues": len(issues),
    }
    with publish_directory(output) as dest:
        write_json(dest / "cards.json", ordered)
        write_json(dest / "old_cards.json", ordered[:old_size])
        write_json(dest / "new_cards.json", ordered[old_size:])
        write_json(dest / "issues.json", issues)
        for n in available:
            write_json(dest / f"cards_{n}.json", ordered[:n])
        write_json(dest / "manifest.json", info)
    return info


def _check_run(summary, report, cards, candidates, decisions):
    counts = report["counts"]
    if len(cards) != summary["cards"] or source_counts(cards) != summary["sources"]:
        raise ValueError("Карточки или разбивка по источникам не совпадают со сводкой")
    if len(candidates) != summary["candidate_pairs"] or counts["candidate_pairs"] != len(candidates):
        raise ValueError("Число кандидатов расходится со сводкой или отчётом")
    by_id = {card["card_id"]: card for card in cards}
    keys = set()
    for row in candidates:
        key = pair_key(row)
        if not key <= by_id.keys():
            raise ValueError("Кандидат содержит неизвестный ID")
        if len(key) != 2 or key in keys:
            raise ValueError("В кандидатах есть повтор или пара карточки с собой")
        for side in ("left", "right"):
            if row[side] != by_id.get(row[f"{side}_id"]):
                raise ValueError(f"Карточка в запросе кандидата отличается от входа: {row[f'{side}_id']}")
        keys.add(key)
    if decisions is None:
        return
    validated = validate_decisions(decisions, cards, candidates)
    if {pair_key(row) for row in validated} != keys:
        raise ValueError("Для части кандидатов отсутствуют решения")
    labels = Counter(row["label"] for row in validated if not row.get("error"))
    if labels != summary["decisions_after_address_checks"]:
        raise ValueError("Распределение меток расходится со сводкой")
    if len(validated) - sum(labels.values()) != summary["model_errors"]:
        raise ValueError("Число ошибок модели расходится со сводкой")
    if any(row.get("model") != summary["model"] for row in decisions):
        raise ValueError("Модель в решениях расходится со сводкой")


def archive_run(report_dir, output, *, cards=None, candidates=None, decisions=None, gold=None):
    inputs = {"cards": cards, "candidates": candidates, "decisions": decisions, "gold": gold}
    present = {key for key, path in inputs.items() if path is not None}
    if present & REQUIRED and not INPUTS <= present:
        raise ValueError("Передайте вместе --cards и --candidates. Решения и эталон необязательны.")
    files = {name: report_dir / name for name in REPORTS}
    files.update({RUN_FILES[key]: inputs[key] for key in present})
    with publish_directory(output) as dest:
        artifacts = {}
        for name, source in files.items():
            target = dest / name
            copyfile(source, target)
            artifacts[name] = {
                "from": str(source), "sha256": sha256(target.read_bytes()).hexdigest(),
            }
        manifest = _describe_run(dest, present)
        manifest["original_report_dir"] = str(report_dir)
        manifest["files"] = artifacts
        write_json(dest / "manifest.json", manifest)
    return manifest


def _describe_run(dest, present):
    summary = read_json(dest / "summary.json")
    report = read_json(dest / "matcher_report.json")
    contents = (dest / "results.txt").read_text(encoding="utf-8-sig")
    embedded, _ = json.JSONDecoder().raw_decode(contents[contents.index("{"):])
    if summary != embedded or summary["candidate_pairs"] != report["counts"]["candidate_pairs"]:
        raise ValueError("Три файла отчёта относятся к разным результатам")
    if summary["gold_available"] != report["counts"]["gold_pairs"]:
        raise ValueError("Не совпадает количество эталонных пар")
    status = "reports_only"
    if INPUTS <= present:
        status = "inputs_verified"
        decisions = None
        if "decisions" in present:
            decisions = decode_jsonl((dest / RUN_FILES["decisions"]).read_bytes())
            status = "input_and_decisions_verified"
        cards = validate_cards(read_json(dest / RUN_FILES["cards"]))
        _check_run(summary, report, cards,
                   decode_jsonl((dest / RUN_FILES["candidates"]).read_bytes()),
                   decisions)
        if "gold" in present:
            from src.analyzer import load_gold

            gold_rows = load_gold(dest / RUN_FILES["gold"], {c["card_id"] for c in cards})
            if len(gold_rows) != summary["gold_available"]:
                raise ValueError("Число пар в эталоне расходится со сводкой")
    original_report = re.search(r"^Отчёт: (.+)$", contents, re.MULTILINE)
    return {
        "status": status,
        "run_status": summary["status"],
        "missing_artifacts": sorted(RUN_FILES[key] for key in REQUIRED - present),
        "model": summary["model"], "cards": summary["cards"], "sources": summary["sources"],
        "candidate_pairs": summary["candidate_pairs"],
        "path_recorded_in_results": original_report.group(1).strip() if original_report else None,
    }
