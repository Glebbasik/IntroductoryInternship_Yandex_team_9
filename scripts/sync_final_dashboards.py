"""Опубликовать сохранённые HTML из examples вместе с данными именно этих прогонов."""

import csv
import json
from collections import Counter
from pathlib import Path
from shutil import copyfile

from scripts.run_dashboard import write_example_data
from src.dashboard.builder import validate_snapshot

EXAMPLES = {"replay": "spb_146", "spb": "spb_1007"}


def read_snapshot(report):
    page = report.read_text(encoding="utf-8")
    marker = '<script id="snapshot" type="application/json">'
    if page.count(marker) != 1:
        raise ValueError(f"{report}: ожидается один снимок данных")
    snapshot = json.loads(page.split(marker, 1)[1].split("</script>", 1)[0])
    validate_snapshot(snapshot)
    return snapshot


def write_csv(path, header, rows, *, encoding="utf-8"):
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    with path.open("w", encoding=encoding, newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows([safe(value) for value in row] for row in rows)


def publish(report, target, snapshot):
    summary, details = snapshot["summary"], snapshot["details"]
    cards = {card["id"]: card for card in details["cards"]}
    decisions = {(row["left_id"], row["right_id"]): row for row in details["decisions"]}
    review = [{k: v for k, v in row.items() if k != "origin"}
              for row in details["review"] if row["origin"] == "graph"]
    queue = []
    reasons = Counter()
    for entry in review:
        left, right = entry["left_id"], entry["right_id"]
        a, b = cards[left], cards[right]
        row = decisions[left, right]
        previous = row["previous_decision"]
        reasons[row["reason"]] += 1
        queue.append([a["name"], a["address"], a["url"], b["name"], b["address"], b["url"],
                      previous["label"], previous["reason"], row["label"], row["reason"], entry["reason"]])
    audit = {
        "previous_labels": Counter(row["previous_decision"]["label"] for row in decisions.values()),
        "local_labels": summary["decisions_after_address_checks"],
        "review_causes": reasons,
        "group_sizes": Counter(len(group["card_ids"]) for group in details["components"]),
        "links": {key: len(rows) for key, rows in details["graph_links"].items()},
    }

    write_example_data(snapshot, target)
    for name, data in (("components", details["components"]), ("graph_links", details["graph_links"]),
                       ("review", review), ("audit", audit)):
        (target / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8")
    write_csv(target / "components.csv", ["component_id", "card_id"],
              ((group["component_id"], uid) for group in details["components"] for uid in group["card_ids"]))
    write_csv(target / "review.csv", ["Карточка A", "Адрес A", "URL A", "Карточка B", "Адрес B", "URL B",
                                      "Прежняя метка", "Прежнее обоснование", "Локальная метка",
                                      "Обоснование правил", "Причина графа"], queue, encoding="utf-8-sig")
    copyfile(report, target / "report.html")


def main():
    pending = []
    for name, folder in EXAMPLES.items():
        report = Path("examples") / name / "report.html"
        snapshot = read_snapshot(report)
        summary = snapshot["summary"]
        if summary["mode"] != "local" or f'spb_{summary["cards"]}' != folder:
            raise ValueError(f"{report}: неверный прогон для {folder}")
        pending.append((report, Path("final_dashboards") / folder, snapshot))
    for report, target, snapshot in pending:
        publish(report, target, snapshot)
        print(f'{report} → {target}, на проверку {snapshot["summary"]["graph_review_pairs"]}')


if __name__ == "__main__":
    main()
