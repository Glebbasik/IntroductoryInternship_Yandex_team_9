"""Последовательный запуск классификатора с возобновлением по содержимому запроса."""

import hashlib
import json
import logging
from collections import Counter
from pathlib import Path
from time import perf_counter

from src.matcher.model import LABELS, ModelConfig, ModelError, classify_pair, request_body

logger = logging.getLogger(__name__)


def _save(path: Path, row: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def _read_cache(path: Path) -> dict | None:
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        row = None
    if (
        isinstance(row, dict)
        and row.get("request_id") == path.stem
        and row.get("label") in LABELS
        and isinstance(row.get("elapsed_s"), (int, float))
        and {"left_id", "right_id", "reasons", "model"} <= row.keys()
    ):
        return row
    logger.warning("Повреждён кэш %s, запрос будет выполнен повторно", path.name)
    return None


def classify_file(source: Path, target: Path, config: ModelConfig) -> None:
    """Сохранить результат каждой пары. Успешные ответы общие для выборки и полного запуска."""
    cache = target.parent / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    labels = Counter()
    errors = consecutive_errors = reused = 0
    elapsed = 0.0
    start = perf_counter()
    with source.open(encoding="utf-8") as inputs, target.open("w", encoding="utf-8") as output:
        for index, line in enumerate(inputs, 1):
            pair = json.loads(line)
            # Изменение карточек, модели, промпта или схемы сбрасывает старый ответ.
            key = json.dumps([config.base_url, pair, request_body(pair, config.model)], sort_keys=True)
            fingerprint = hashlib.sha256(key.encode()).hexdigest()
            path = cache / f"{fingerprint}.json"
            row = _read_cache(path)
            cached = row is not None
            if cached:
                reused += 1
            else:
                row = {field: pair[field] for field in ("left_id", "right_id", "reasons")}
                row.update(model=config.model, request_id=fingerprint, label=None)
                before = perf_counter()
                try:
                    row["label"] = classify_pair(pair, config=config)
                except ModelError as error:
                    row["error"] = str(error)
                row["elapsed_s"] = round(perf_counter() - before, 3)
                if row["label"] in LABELS:
                    _save(path, row)
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            if row["label"] is None:
                errors += 1
                consecutive_errors += 1
                logger.error("Пара %s–%s: %s", row["left_id"], row["right_id"], row["error"])
                if consecutive_errors >= 3:
                    raise ModelError("Три ошибки подряд. Проверьте Ollama и повторите запуск.")
                continue
            consecutive_errors = 0
            labels[row["label"]] += 1
            elapsed += row["elapsed_s"]
            logger.info(
                "%d. Пара %s–%s: %s (%.3f с)%s", index, row["left_id"], row["right_id"],
                row["label"], row["elapsed_s"], " из кэша" if cached else "",
            )
    total = sum(labels.values())
    logger.info(
        "Ответов=%d, из кэша=%d, ошибок=%d, среднее время ответа=%.3f с, запуск=%.2f с, метки=%s",
        total, reused, errors, elapsed / total if total else 0, perf_counter() - start, dict(labels),
    )
    if errors:
        raise ModelError(f"Пар с ошибками: {errors}. Повторите запуск для их обработки.")
