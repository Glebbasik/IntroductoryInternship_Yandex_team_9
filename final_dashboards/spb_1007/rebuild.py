"""Пересобрать отчёт из корня проекта через python -m final_dashboards.spb_1007.rebuild."""

import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from scripts.run_candidates import CONTROL_PAIRS
from scripts.run_matching import build_review, make_requests, validate_decisions, write_components
from src.analyzer import load_gold
from src.analyzer.matcher_output import evaluate_matcher
from src.dashboard.builder import build_snapshot, write_dashboard
from src.dataset.snapshots import archive_run
from src.graph import build_graph
from src.matcher.candidates import build_pairs
from src.matcher.llm import check_addresses

HERE = Path(__file__).resolve().parent
SOURCE = Path("examples/dataset/spb_snapshot")
PREDICTIONS = HERE / "predictions.jsonl"
CAUSES = {
    "street_house": "Различаются улица и номер дома",
    "missing_address": "Нет адреса",
    "multiple_addresses": "Указано несколько адресов",
    "address_conflict": "Конфликт адресов при объединении",
    "forbidden_pair": "Запрет между участниками групп",
    "uncertain": "Неопределённый ответ модели",
}


def read(path):
    return json.loads(path.read_bytes())


def load_run(folder):
    """Проверить идентификаторы, порядок и причины отбора всех пар снимка."""
    checksums = read(SOURCE / "manifest.json")["sha256"]
    with ZipFile(SOURCE / "inputs.zip") as archive:
        for name in ("cards.json", "candidates.jsonl", "gold_available.csv"):
            data = archive.read(name)
            if sha256(data).hexdigest() != checksums[name]:
                raise ValueError(f"Контрольная сумма файла {name} не совпала")
            (folder / name).write_bytes(data)

    gold = folder / "gold_available.csv"
    candidates = folder / "candidates.jsonl"
    archive_run(SOURCE, folder / "verified", cards=folder / "cards.json",
                candidates=candidates, decisions=PREDICTIONS, gold=gold)
    cards = read(folder / "cards.json")
    pairs = build_pairs(cards)
    requests = [json.loads(line) for line in candidates.read_bytes().splitlines()]
    if requests != make_requests(cards, pairs):
        raise ValueError("Исходные запросы отличаются от пересчитанных")
    original = [json.loads(line) for line in PREDICTIONS.read_bytes().splitlines()]
    rows = validate_decisions(original, cards, pairs)
    for row, query in zip(rows, requests, strict=True):
        if any(row[k] != query[k] for k in ("left_id", "right_id", "reasons")):
            raise ValueError("Порядок пар или причины отбора отличаются от снимка")
        before = {**row, **row.get("model_answer", {})}
        result = check_addresses(query, before)
        if any(row[k] != result[k] for k in ("label", "reason")):
            raise ValueError("Не удалось воспроизвести адресную проверку")
    return cards, pairs, requests, rows, gold


def cause(entry, row):
    if entry["reason"] != "uncertain":
        return entry["reason"]
    if "model_answer" not in row:
        return "uncertain"
    # В сохранённой выгрузке адресные проверки возвращали только текст.
    for fragment, code in (("нет адреса", "missing_address"),
                           ("несколько адресов", "multiple_addresses"),
                           ("номера домов", "street_house")):
        if fragment in row["reason"]:
            return code
    raise ValueError(f"Неизвестная причина пересмотра: {row['reason']}")


def audit_queue(cards, rows, graph):
    answers = {(r["left_id"], r["right_id"]): r for r in rows}
    by_id = {card["card_id"]: card for card in cards}
    counts = Counter()
    queue = []
    for entry in graph.review:
        ids = entry["left_id"], entry["right_id"]
        row = answers[ids]
        if "review_cause" in row:
            raise ValueError("Повтор пары в очереди графа")
        code = cause(entry, row)
        counts[code] += 1
        row["review_cause"] = code
        before = row.get("model_answer", row)
        fields = []
        for cid in ids:
            card = by_id[cid]
            fields.extend([card["raw"]["name"], card["norm"]["address"], card["url"]])
        blocked = json.dumps(entry["blocked_by"], ensure_ascii=False) if entry.get("blocked_by") else ""
        queue.append([CAUSES[code], *fields, before["label"], before["reason"],
                      row["label"], row["reason"], entry["reason"], blocked])
    audit = {
        "original_labels": Counter(r.get("model_answer", r)["label"] for r in rows),
        "review_causes": {key: counts[key] for key in CAUSES if counts[key]},
        "cause_titles": CAUSES,
        "group_sizes": Counter(len(group["card_ids"]) for group in graph.components),
        "links": {key: len(links) for key, links in graph.links.items()},
    }
    return audit, queue


def write_queue(queue):
    def safe(cell):
        if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + cell
        return cell

    with (HERE / "review.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["Причина проверки", "Карточка A", "Адрес A", "URL A", "Карточка B",
                         "Адрес B", "URL B", "Метка модели", "Обоснование модели",
                         "После проверки адресов", "Обоснование после проверки", "Причина графа",
                         "Запрещённая связь"])
        writer.writerows([safe(cell) for cell in row] for row in queue)


def render(snapshot, folder):
    """Расширения для этого отчёта, без изменений общего шаблона и других прогонов."""
    temp = folder / "report.html"
    write_dashboard(snapshot, temp)
    page = temp.read_text(encoding="utf-8")
    additions = [
        ("const tags = [result];",
         'const tags = [result]; if (answer?.review_cause) tags.push("cause_"+answer.review_cause);'),
        ('setPairFilter = explorer("pairs",', '''for(const [id,n] of Object.entries(details.audit.review_causes))
    filters.push(["cause_"+id, details.audit.cause_titles[id]+" · "+count(n)]);
  setPairFilter = explorer("pairs",'''),
        ('annotate(content, "Ответ до проверки", row.answer?.model_answer?.label);',
         '''if(row.answer?.model_answer){
          annotate(content, "Ответ до проверки", label(row.answer.model_answer.label));
          annotate(content, "Объяснение модели", row.answer.model_answer.reason);
        }'''),
        ('navigate("overview");', 'navigate("overview");\n' + (HERE / "audit.js").read_text(encoding="utf-8")),
        ("</head>", "<style>\n" + (HERE / "audit.css").read_text(encoding="utf-8") + "</style></head>"),
    ]
    for anchor, replacement in additions:
        if page.count(anchor) != 1:
            raise ValueError(f"Изменился шаблон отчёта. Проверьте фрагмент {anchor}")
        page = page.replace(anchor, replacement, 1)
    (HERE / "report.html").write_text(page, encoding="utf-8")


def reconstruct(folder):
    """Восстановить граф и отчёт по сохранённым ответам без вызовов модели."""
    cards, pairs, requests, rows, gold = load_run(folder)
    graph = build_graph(cards, rows)
    evaluation = evaluate_matcher(gold, cards, requests, rows, graph.components,
                                  prompt_controls=CONTROL_PAIRS.values())
    if evaluation != read(SOURCE / "matcher_report.json"):
        raise ValueError("Оценка отличается от исходного прогона")
    review, missing = build_review(cards, pairs, rows, graph.review, load_gold(gold))
    summary = read(SOURCE / "summary.json")
    snapshot = build_snapshot(cards, pairs, rows, graph.components, review, missing, evaluation,
                              mode="archive", seconds=summary["seconds_through_graph_this_run"])
    if any(v != summary[k] for k, v in snapshot["summary"].items() if k != "mode"):
        raise ValueError("Сводка отличается от исходного прогона")
    snapshot["summary"].update(summary, city="Санкт-Петербург")
    snapshot["details"]["graph_links"] = graph.links
    return snapshot, cards, rows, graph


def build(folder):
    snapshot, cards, rows, graph = reconstruct(folder)
    audit, queue = audit_queue(cards, rows, graph)
    snapshot["details"]["audit"] = audit
    render(snapshot, folder)
    write_components(folder / "components.csv", graph.components)
    (HERE / "components.csv").write_text((folder / "components.csv").read_text(encoding="utf-8"), encoding="utf-8")
    write_queue(queue)
    for name, data in [("components", graph.components), ("graph_links", graph.links),
                       ("review", graph.review), ("audit", audit)]:
        (HERE / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Карточек {len(cards)}, пар {len(rows)}, групп {len(graph.components)}, на проверку {len(queue)}")


if __name__ == "__main__":
    with TemporaryDirectory() as temp_dir:
        build(Path(temp_dir))
