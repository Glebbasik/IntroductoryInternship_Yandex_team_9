"""Reproduce the matching pipeline in live or saved-decisions mode."""

import argparse
import csv
import json
import logging
from pathlib import Path
from time import perf_counter

from src.analyzer import load_gold
from src.analyzer.matcher_output import evaluate_matcher
from src.dashboard.builder import build_snapshot, write_dashboard
from src.dashboard.report import render_report
from src.graph import build_graph
from src.matcher.cards import CSV_FIELDS, prepare_cards
from src.matcher.candidates import build_pairs
from src.normalizer import normalize_card

logger = logging.getLogger(__name__)
DEFAULT_CSV = Path("data/extracted_websites.csv")
DEFAULT_GOLD = Path("tests/fixtures/gold.csv")
DEFAULT_OUTPUT = Path("data/processed")
DEFAULT_REPORT = Path("src/dashboard/report.md")

# All four matcher labels, plus aliases used by earlier graph/analyzer code.
LABELS = {
    "same_location": "same_branch",
    "same_branch": "same_branch",
    "duplicate": "same_branch",
    "different_branch": "different_branch",
    "different_company": "different_company",
    "unclear": "uncertain",
    "uncertain": "uncertain",
    None: None,
}


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def decode_jsonl(data):
    rows = []
    for number, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        if line.strip():
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Строка {number}: некорректный JSON ({exc.msg})") from exc
            if not isinstance(row, dict):
                raise ValueError(f"Строка {number}: ожидается JSON-объект")
            rows.append(row)
    return rows


def pair_key(row):
    return frozenset((row["left_id"], row["right_id"]))


def prepare_input(path):
    """Use prepare_cards; explicitly log rows that normalization rejects."""
    eligible, original_numbers, excluded = [], [], []
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        header = reader.fieldnames or []
        names = header if "url" in header else [CSV_FIELDS.get(key, key) for key in header]
        required = {"company_id", "url", "address", "city"}
        if not required.issubset(names) or len(names) != len(set(names)):
            raise ValueError("Проверьте заголовки CSV. Обязательные поля: company_id, URL, адрес точки, город")
        for number, row in enumerate(reader, 1):
            if None in row or None in row.values():
                raise ValueError(f"Запись {number}: неверное число полей CSV")
            fields = (
                dict(row) if "url" in row
                else {CSV_FIELDS.get(key, key): value for key, value in row.items()}
            )
            normal = normalize_card(fields)
            if normal is None or not normal["norm"]["city"]:
                excluded.append({
                    "card_id": fields.get("url"),
                    "flags": ["excluded_city"],
                    "sources": [{"row_number": number, "raw": dict(row)}],
                })
                continue
            eligible.append(row)
            original_numbers.append(number)

    # Preserve original row numbers and explicitly record rejected input rows.
    cards, issues = prepare_cards(eligible)
    for issue in issues:
        for source in issue["sources"]:
            source["row_number"] = original_numbers[source["row_number"] - 1]
    return cards, excluded + issues


def make_requests(cards, pairs):
    by_id = {card["card_id"]: card for card in cards}
    if len(by_id) != len(cards):
        raise ValueError("Повторяющийся card_id")
    return [
        {**pair, "left": by_id[pair["left_id"]], "right": by_id[pair["right_id"]]}
        for pair in pairs
    ]


def classify_pairs(cards, pairs, target):
    """Use the team LLM stream; persist each answer, including its reason."""
    from src.matcher import classify_pairs as classify_stream
    from src.matcher.model import ModelConfig, check_model

    config = ModelConfig.from_env()
    check_model(config)
    with target.open("w", encoding="utf-8", newline="") as file:
        for index, decision in enumerate(classify_stream(cards, pairs, config=config), 1):
            row = {**decision, "model": config.model}
            reason = row.get("reason") or ""
            # The stream exposes individual failures in the explanation string.
            if row["label"] == "uncertain" and reason.startswith("Техническая ошибка:"):
                row["error"] = reason
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
            file.flush()
            logger.info("%d/%d: %s — %s: %s", index, len(pairs),
                        row["left_id"], row["right_id"], row["label"])


def adapt_replay_ids(rows, csv_path):
    """Translate legacy integer IDs using the team's loader on the same CSV."""
    for row in rows:
        if not {"left_id", "right_id", "label"} <= row.keys():
            raise ValueError("В решении нужны left_id, right_id и label")
    ids = [row[field] for row in rows for field in ("left_id", "right_id")]
    if all(isinstance(value, str) for value in ids):
        return rows, False
    if not all(type(value) is int for value in ids):
        raise ValueError("ID в файле решений должны быть либо URL, либо целыми номерами записей")

    from scripts.run_candidates import load_cards

    legacy_cards = load_cards(csv_path)
    by_id = {}
    seen_urls = set()
    for card in legacy_cards:
        card_id, url = card["card_id"], card["url"]
        if not url or card_id in by_id or url in seen_urls:
            raise ValueError(f"Неоднозначное соответствие ID и URL: {card_id!r}, {url!r}")
        by_id[card_id] = url
        seen_urls.add(url)

    converted = []
    for row in rows:
        a, b = row["left_id"], row["right_id"]
        if a not in by_id or b not in by_id:
            raise ValueError(f"Числовой ID отсутствует в текущей выгрузке: {row}")
        converted.append({
            **row, "left_id": by_id[a], "right_id": by_id[b],
            "source_ids": {"left_id": a, "right_id": b},
        })
    return converted, True


def validate_decisions(rows, cards, pairs):
    by_id = {card["card_id"]: card for card in cards}
    ids = by_id.keys()
    valid_pairs = {pair_key(pair) for pair in pairs}
    seen, decisions = set(), []
    for row in rows:
        key = pair_key(row)
        if len(key) != 2 or not key <= ids:
            raise ValueError(f"Неизвестный или некорректный ID решения: {row}")
        for side in ("left", "right"):
            if side in row and row[side] != by_id[row[f"{side}_id"]]:
                raise ValueError("Вложенная карточка решения относится к другому снимку")
        if key not in valid_pairs:
            raise ValueError(f"Решение относится не к текущим кандидатам: {row}")
        if key in seen:
            raise ValueError(f"Повтор решения для пары: {row}")
        seen.add(key)
        label = row["label"]
        for field in ("label", "reason", "model"):
            if row.get(field) is not None and not isinstance(row[field], str):
                raise ValueError(f"В решении поле {field} должно быть строкой или null")
        if "model_answer" in row and (
            not isinstance(row["model_answer"], dict) or "label" not in row["model_answer"]
        ):
            raise ValueError("Некорректное поле model_answer в решении")
        if label not in LABELS:
            raise ValueError(f"Неизвестная метка: {label!r}")
        result = {**row, "label": LABELS[label]}
        if label != result["label"] and "model_answer" not in result:
            result["model_answer"] = {"label": label, "reason": row.get("reason")}
        reason = row.get("reason") or ""
        if result["label"] == "uncertain" and reason.startswith("Техническая ошибка:"):
            result.setdefault("error", reason)
        if label is None:
            result["error"] = result.get("error") or "Ответ модели отсутствует"
        if result.get("error"):
            # Never allow a failed response to create an edge or a prohibition.
            result["label"] = "uncertain"
        elif "error" in result:
            result.pop("error")
        decisions.append(result)
    return decisions


def same_file(first, second):
    if first.resolve() == second.resolve():
        return True
    return first.exists() and second.exists() and first.samefile(second)


def build_review(cards, pairs, decisions, graph_review, gold):
    """Keep graph conflicts, candidate review and missing responses distinct."""
    by_id = {c["card_id"]: c for c in cards}
    answers = {pair_key(row): row for row in decisions}
    review = [{**row, "origin": "graph"} for row in graph_review]
    unverified = []
    for pair in pairs:
        left, right = pair["left_id"], pair["right_id"]
        row = answers.get(pair_key(pair))
        if row is None or row["label"] is None or row.get("error"):
            unverified.append({
                "left_id": left, "right_id": right,
                "reason": "not_classified" if row is None else "model_error",
                "error": None if row is None else row.get("error"),
            })
            continue
        flags = set(by_id[left].get("flags", [])) | set(by_id[right].get("flags", []))
        reasons = flags & {"missing_address", "multiple_addresses"}
        if row["label"] in ("same_branch", "uncertain"):
            reasons.add(row["label"])
        if reasons:
            review.append({
                "left_id": left, "right_id": right,
                "reason": " | ".join(sorted(reasons)),
                "origin": "matcher_review",
                "label": row["label"],
            })

    by_url = {card["url"]: card["card_id"] for card in cards}
    for row in gold:
        if row["expected_label"] == "uncertain":
            review.append({
                "left_id": by_url[row["left_id"]],
                "right_id": by_url[row["right_id"]],
                "reason": row["reason"],
                "origin": "gold_uncertain",
            })
    return review, unverified


def write_components(path, components):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["component_id", "card_id"])
        writer.writeheader()
        for component in components:
            for card_id in component["card_ids"]:
                writer.writerow({"component_id": component["component_id"], "card_id": card_id})


def run_pipeline(csv_path, output, report_path, *, live=False, decisions_path=None, gold_path=None):
    if live == (decisions_path is not None):
        raise ValueError("Укажите ровно один режим: --live или --decisions")
    csv_path, output, report_path = map(Path, (csv_path, output, report_path))
    decisions_path = Path(decisions_path) if decisions_path is not None else None
    html_path = output / "report.html"
    data_path = output / "dashboard_data.json"
    target = output / "decisions.jsonl"
    artifacts = [
        output / name for name in (
            "cards.jsonl", "pairs.jsonl", "components.csv", "graph_links.json",
            "review.jsonl", "unverified.jsonl", "issues.jsonl", "evaluation.json",
        )
    ] + [report_path, html_path, data_path]
    partial = output / "decisions.partial.jsonl"
    if live:
        artifacts.append(partial)
    all_outputs = artifacts + [target]
    for index, artifact in enumerate(all_outputs):
        if any(same_file(artifact, other) for other in all_outputs[index + 1:]):
            raise ValueError(f"Выходные пути совпадают: {artifact}")
    protected = [csv_path] + ([Path(gold_path)] if gold_path else [])
    if any(same_file(path, target) for path in protected):
        raise ValueError("Файл решений совпадает с исходным CSV или gold")
    if decisions_path is not None:
        protected.append(decisions_path)
    for path in protected:
        if any(same_file(path, artifact) for artifact in artifacts):
            raise ValueError(f"Входной файл совпадает с выходным: {path}")

    started = perf_counter()
    cards, issues = prepare_input(csv_path)
    pairs = build_pairs(cards)
    requests = make_requests(cards, pairs)
    gold = load_gold(gold_path, (c["url"] for c in cards)) if gold_path else []
    # Validate replay input before any output is changed.
    if decisions_path is not None:
        original_bytes = decisions_path.read_bytes()
        replay_rows, converted_ids = adapt_replay_ids(decode_jsonl(original_bytes), csv_path)
        decisions = validate_decisions(replay_rows, cards, pairs)
        incomplete = len(decisions) < len(pairs) or any(d.get("error") for d in decisions)
        if incomplete and target.exists() and not same_file(decisions_path, target):
            previous = decode_jsonl(target.read_bytes())
            if previous != replay_rows:
                raise ValueError("Неполный прогон заменит сохранённые решения. Укажите отдельный --output")
        source = f"Повторный показ: сохранённые ответы из {decisions_path}"
        if incomplete:
            source += ". Неполный прогон"
        if converted_ids:
            source += " (числовые ID переведены в URL по текущему CSV)"
    else:
        source = "Локальная модель Ollama (режим --live)"

    output.mkdir(parents=True, exist_ok=True)
    if live:
        from src.matcher.model import ModelError

        # До полного прогона оставляем предыдущий файл решений доступным для replay.
        try:
            classify_pairs(cards, pairs, partial)
        except ModelError as error:
            logger.error("Не удалось запустить классификацию: %s", error)
            return 1
        decisions = validate_decisions(decode_jsonl(partial.read_bytes()), cards, pairs)
    elif not same_file(decisions_path, target):
        # Never rewrite the input file, including replay from canonical output.
        # External legacy decisions are saved using canonical URL IDs.
        if converted_ids:
            write_jsonl(target, replay_rows)
        else:
            target.write_bytes(original_bytes)

    write_jsonl(output / "cards.jsonl", cards)
    write_jsonl(output / "pairs.jsonl", requests)
    write_jsonl(output / "issues.jsonl", issues)
    graph = build_graph(cards, decisions)
    components, graph_review = graph.components, graph.review
    seconds_through_graph = perf_counter() - started
    members = [card_id for group in components for card_id in group["card_ids"]]
    if len(members) != len(cards) or set(members) != {card["card_id"] for card in cards}:
        raise ValueError("Компоненты не являются разбиением подготовленных карточек")

    review, unverified = build_review(cards, pairs, decisions, graph_review, gold)
    if live:
        if unverified:
            source += f". Неполный запуск, ответы сохранены в {partial}"
            logger.warning("Неполный запуск. Ответы сохранены в %s", partial)
        else:
            partial.replace(target)
    write_components(output / "components.csv", components)
    (output / "graph_links.json").write_text(
        json.dumps(graph.links, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_jsonl(output / "review.jsonl", review)
    write_jsonl(output / "unverified.jsonl", unverified)

    evaluation = None
    if gold_path:
        from scripts.run_candidates import CONTROL_PAIRS

        evaluation = evaluate_matcher(
            gold_path, cards, requests, decisions,
            components,
            prompt_controls=CONTROL_PAIRS.values(),
        )
    (output / "evaluation.json").write_text(
        json.dumps(evaluation, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = render_report(
        cards, pairs, decisions, components, review, unverified,
        issues, source, gold, evaluation,
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    snapshot = build_snapshot(
        cards, pairs, decisions, components, review, unverified, evaluation,
        mode="live" if live else "replay", seconds=seconds_through_graph,
    )
    snapshot["details"]["graph_links"] = graph.links
    write_dashboard(snapshot, html_path, data_path)
    print(f"HTML: {html_path}")
    print(f"Карточек: {len(cards)}, кандидатов: {len(pairs)}, компонент: {len(components)}")
    print(f"Непроверенных пар: {len(unverified)}. Отчёт: {report_path}")
    return 1 if live and unverified else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--decisions", type=Path)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    gold_mode = parser.add_mutually_exclusive_group()
    gold_mode.add_argument("--gold", type=Path)
    gold_mode.add_argument("--no-gold", action="store_true")
    args = parser.parse_args(argv)
    gold = args.gold or (DEFAULT_GOLD if DEFAULT_GOLD.is_file() else None)
    if args.no_gold:
        gold = None
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return run_pipeline(
        args.csv, args.output, args.report,
        live=args.live, decisions_path=args.decisions, gold_path=gold,
    )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, csv.Error, KeyError) as exc:
        raise SystemExit(f"Ошибка сопоставления: {exc}") from exc
