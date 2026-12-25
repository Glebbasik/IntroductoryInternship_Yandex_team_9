"""Построчная запись решений, возобновление и оценка длительности."""

import hashlib
import json
import logging
from collections import Counter
from pathlib import Path
from time import perf_counter

from .llm import check_addresses, decide
from .model import ModelConfig, ModelError, check_model, request_body, validate_answer

logger = logging.getLogger(__name__)


def _save(path: Path, row: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def _read_cache(path: Path, pair: dict) -> dict | None:
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
        if (
            isinstance(row, dict)
            and row.get("request_id") == path.stem
            and isinstance(row.get("elapsed_s"), (int, float))
            and row["elapsed_s"] >= 0
            and "error" not in row
            and all(row.get(k) == pair[k] for k in ("left_id", "right_id", "reasons"))
            and "model" in row
        ):
            validate_answer({"label": row.get("label"), "reason": row.get("reason")})
            return row
    except FileNotFoundError:
        return None
    except (ValueError, ModelError):
        pass
    logger.warning("Повреждён кэш %s, запрос будет выполнен повторно", path.name)
    return None


def reviewed_row(pair: dict, row: dict) -> dict:
    """Кэш хранит ответ модели. При пересмотре метки сохраняем оба варианта."""
    result = check_addresses(pair, row)
    if result["label"] != row["label"]:
        return {**row, **result, "model_answer": {"label": row["label"], "reason": row["reason"]}}
    return row


def classify_file(
    source: Path, target: Path, config: ModelConfig, *, benchmark_total: int | None = None,
) -> None:
    """Каждый ответ сразу доступен на диске. Пробный замер обходит чтение кэша."""
    check_model(config)
    cache = target.parent / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    labels = Counter()
    errors = reused = 0
    start = perf_counter()
    with source.open(encoding="utf-8") as inputs, target.open("w", encoding="utf-8") as output:
        for index, line in enumerate(inputs, 1):
            pair = json.loads(line)
            key = json.dumps([config.base_url, pair, request_body(pair, config.model)], sort_keys=True)
            fingerprint = hashlib.sha256(key.encode()).hexdigest()
            path = cache / f"{fingerprint}.json"
            row = _read_cache(path, pair) if benchmark_total is None else None
            cached = row is not None
            if cached:
                reused += 1
            else:
                before = perf_counter()
                decision, error = decide(pair, config)
                row = dict(
                    decision, reasons=pair["reasons"], model=config.model,
                    request_id=fingerprint, elapsed_s=round(perf_counter() - before, 3),
                )
                if error is None:
                    _save(path, row)
                else:
                    row["error"] = error
                    errors += 1
                    logger.error("Пара %s–%s: %s", row["left_id"], row["right_id"], error)
            row = reviewed_row(pair, row)
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            labels[row["label"]] += 1
            logger.info(
                "%d. Пара %s–%s: %s (%.3f с)%s", index, row["left_id"], row["right_id"],
                row["label"], row["elapsed_s"], " из кэша" if cached else "",
            )
    total = sum(labels.values())
    elapsed = perf_counter() - start
    logger.info("Решений=%d, из кэша=%d, ошибок=%d, запуск=%.2f с, метки=%s",
                total, reused, errors, elapsed, dict(labels))
    if benchmark_total is not None and total:
        estimate = round(elapsed / total * benchmark_total, 2) if not errors else None
        _save(target.with_name("benchmark.json"), {
            "model": config.model, "pairs": total, "errors": errors,
            "elapsed_s": round(elapsed, 3), "mean_s": round(elapsed / total, 3),
            "total_pairs": benchmark_total, "estimated_full_s": estimate,
        })
        if estimate is not None:
            logger.info("Оценка для %d пар без кэша: %.1f мин", benchmark_total, estimate / 60)
        else:
            logger.warning("Из-за ошибок оценка времени недостоверна. Повторите замер.")
