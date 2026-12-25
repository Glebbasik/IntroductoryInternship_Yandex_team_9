"""Из корня проекта в WSL: poetry run python -m scripts.run_spb_night

Использует штатные скрипты команды, тот же кэш Ollama-ответов и выборку
output/spb_run. Результаты для передачи сохраняет в output/spb_reports.
Никакие файлы никуда не отправляет.
"""
import fcntl
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from shutil import copyfile
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.run_evaluation import read_json
from src.analyzer.evaluate import load_gold
from src.dataset.snapshots import archive_run, write_json
from src.graph import build_components  # Проверяем зависимости до длительного запуска.
from src.matcher.candidates import build_pairs

MODEL = "qwen3:4b-cpu10"
CARDS = Path("output/spb_run/cards.json")
GOLD = CARDS.with_name("gold_available.csv")
CANDIDATES = Path("output/candidates/candidates.jsonl")
PREDICTIONS = CANDIDATES.with_name("predictions.jsonl")
GRAPH = Path("output/graph")
REPORTS = Path("output/spb_reports")


def pair(row):
    return row["left_id"], row["right_id"]


def run(module, *args, log):
    command = [sys.executable, "-u", "-m", "scripts." + module, *map(str, args)]
    env = dict(os.environ, LLM_MODEL=MODEL, LLM_BASE_URL="http://127.0.0.1:11434/v1")
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace", env=env) as proc:
        for line in proc.stdout:
            print(line, end="", flush=True)
            log.write(line)
        if proc.wait():
            raise SystemExit(f"Остановлено на этапе {module}. См. {log.name}")


def main():
    cards = read_json(CARDS)
    keys = [pair(p) for p in build_pairs(cards)]
    ids = {c["card_id"] for c in cards}
    if not keys or len(ids) != len(cards) or any(c["url"] != c["card_id"] for c in cards):
        raise SystemExit("Проверь входные карточки и уникальность URL.")
    gold = load_gold(GOLD, ids)
    full_gold = load_gold("tests/fixtures/gold.csv")
    if not gold or gold != [r for r in full_gold if set(pair(r)) <= ids]:
        raise SystemExit("Проверь gold_available.csv и соответствие выборке.")
    started = datetime.now().astimezone()
    stamp = started.strftime("%Y%m%d_%H%M%S")
    dest = REPORTS / stamp
    dest.mkdir()
    frozen_cards = dest / "input_cards.json"
    frozen_gold = dest / "gold_available.csv"
    copyfile(CARDS, frozen_cards)
    copyfile(GOLD, frozen_gold)
    if read_json(frozen_cards) != cards or load_gold(frozen_gold, ids) != gold:
        raise SystemExit("Вход изменился во время сохранения снимка.")
    write_json(dest / "run_parameters.json", {
        "started_at": started.isoformat(), "model": MODEL,
        "ollama_base_url": "http://127.0.0.1:11434/v1",
        "classification": "all", "original_cards": str(CARDS), "original_gold": str(GOLD),
    })
    start = time.monotonic()
    print(f"{MODEL} | карточек {len(cards)}, пар {len(keys)}, эталонов {len(gold)}/{len(full_gold)}",
          flush=True)
    with (dest / "run.log").open("w", encoding="utf-8", buffering=1) as log:
        for attempt in range(2):
            run("run_candidates", "--cards", frozen_cards, "--classify", "all", log=log)
            rows = read_json(PREDICTIONS)
            if [pair(r) for r in rows] != keys or any(r["model"] != MODEL for r in rows):
                raise SystemExit("Результаты не совпадают с текущими кандидатами или моделью.")
            errors = sum(bool(r.get("error")) for r in rows)
            if not errors or attempt or errors > 100:
                break
            print(f"Технических ошибок {errors}. Один повтор с кэшем успешных ответов.", flush=True)
        if errors:
            print(f"Осталось технических ошибок: {errors}. Отчёт будет помечен как неполный.")
        run("run_graph", "--cards", frozen_cards, "--predictions", PREDICTIONS, "--output", GRAPH, log=log)
    components = read_json(GRAPH / "components.json")
    if Counter(uid for group in components for uid in group["card_ids"]) != Counter(ids):
        raise SystemExit("Граф не покрывает все карточки ровно один раз.")
    summary = {
        "status": "incomplete" if errors else "complete",
        "model": MODEL, "cards": len(cards), "sources": dict(Counter(c["source"] for c in cards)),
        "candidate_pairs": len(keys), "model_errors": errors,
        "decisions_after_address_checks": dict(Counter(r["label"] for r in rows if not r.get("error"))),
        "components": len(components), "singletons": sum(len(g["card_ids"]) == 1 for g in components),
        "graph_review_pairs": len(read_json(GRAPH / "review.json")),
        "gold_total": len(full_gold), "gold_available": len(gold),
        "gold_by_label": {k: sum(r["expected_label"] == k for r in gold)
                          for k in sorted({r["expected_label"] for r in full_gold})},
        "seconds_through_graph_this_run": round(time.monotonic() - start, 2),
    }
    details = json.dumps(summary, ensure_ascii=False, indent=2)
    (dest / "summary.json").write_text(details + "\n", encoding="utf-8")
    with (dest / "results.txt").open("w", encoding="utf-8", buffering=1) as log:
        log.write("Санкт-Петербург. Сопоставление карточек\n" + details + "\n")
        if errors:
            log.write("ВНИМАНИЕ. В прогоне есть технические ошибки. Отчёт неполный.\n")
        log.write("Метрики рассчитаны по доступным эталонным парам. "
                  "Классы с нулевым числом эталонов не проверены.\n")
        run("run_matcher_evaluation", "--cards", frozen_cards, "--gold", frozen_gold,
            "--candidates", CANDIDATES, "--predictions", PREDICTIONS,
            "--components", GRAPH / "components.json", "--output", dest / "matcher_report.json", log=log)
    snapshot = dest / "snapshot"
    archive_run(dest, snapshot, cards=frozen_cards, candidates=CANDIDATES,
                decisions=PREDICTIONS, gold=frozen_gold)
    for source in (dest / "run_parameters.json", GRAPH / "components.json", GRAPH / "review.json"):
        copyfile(source, snapshot / source.name)
    name = "spb_partial_" if errors else "spb_"
    archive = REPORTS / (name + stamp + ".zip")
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as out:
        for path in sorted(snapshot.iterdir()):
            out.write(path, path.name)
    print(details)
    print("Архив с отчётом:", archive)
    if errors:
        raise SystemExit("Неполный прогон. Проверь журнал и повтори запуск после устранения ошибок.")


if __name__ == "__main__":
    REPORTS.mkdir(exist_ok=True, parents=True)
    with (REPORTS / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Ночной запуск уже идёт.")
        main()
