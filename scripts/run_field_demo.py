"""Учебный пример. Генерирует условный второй срез, сетевых запросов нет."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from src.analyzer.field_comparison import FIELDS, STATUS, detail, later, totals

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "examples/field_demo"
EXAMPLE_DATE = "23.12.2026"
TAG = "K4-02_EXAMPLE"
OUTCOMES = {
    "match": "stable", "different": "changed", "left_missing": "appeared",
    "right_missing": "disappeared", "both_missing": "both_missing",
}


def read_csv(filename):
    with (DATA / filename).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_out(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def select_baseline(pairs, cards):
    """Один URL одного источника учитывается один раз, даже в нескольких парах."""
    selected = set()
    for pair in pairs:
        if pair["proposed_label"] == "duplicate":
            for side in "AB":
                selected.add((pair["source_" + side], pair["url_" + side]))
    index = {}
    for card in cards:
        key = card["source"], card["url"]
        if key in selected:
            if key in index:
                raise ValueError(f"Две исходные записи для {key}")
            index[key] = card
    if selected != set(index):
        raise ValueError("Отсутствует исходная запись")
    return [index[key] for key in sorted(index) if index[key]["date"]]


def make_example(card):
    """Фиксированный сценарий без правки исходной карточки."""
    if not later(card["date"], EXAMPLE_DATE):
        raise ValueError("Условная дата должна быть позже исходной")
    row = dict(card, date=EXAMPLE_DATE, is_example=True, scenario=TAG)
    url = card["url"]
    if url == "https://2gis.ru/firm/70000001033534517":
        row["schedule"] = card["schedule"].replace("Вс: 09:00-23:00", "Вс: 09:00-22:30")
    elif url == "https://2gis.ru/firm/5348553838621288":
        row["services"] += " | Спортивные секции"
    elif url == "https://susanin-fitness.ru/":
        row["schedule"] = "Пн-Пт 07:00-24:00 | Сб,Вс 09:00-23:00"
    elif url == "https://2gis.ru/firm/70000001045732796":
        row["name"] = "NonStop Fitness"
    return row


def compare_time(baseline):
    rows, repeated = [], []
    for old in baseline:
        new = make_example(old)
        repeated.append(new)
        fields = detail(old, new, TAG, temporal=True)["fields"]
        for key, f in fields.items():
            status = OUTCOMES[f["status"]]
            rows.append(dict(scenario=TAG, is_example=True, source=old["source"],
                             url=old["url"], original_date=old["date"], scenario_date=EXAMPLE_DATE,
                             field=key, before=old[key], after=new[key],
                             normalized_before=" | ".join(f["left"]),
                             normalized_after=" | ".join(f["right"]),
                             raw_changed=old[key] != new[key], outcome=status))
    summary = []
    for field in FIELDS:
        freq = Counter(r["outcome"] for r in rows if r["field"] == field)
        if sum(freq.values()) != len(baseline):
            raise ValueError("Нарушена сумма категорий")
        summary.append(dict(scenario=TAG, field=field, cards=len(baseline),
                            comparable=freq["stable"] + freq["changed"],
                            **{k: freq[k] for k in OUTCOMES.values()}))
    return repeated, rows, summary


def source_stats(pairs, values):
    """Используем зафиксированные нормализованные значения из разбора 120 пар."""
    fields = defaultdict(dict)
    for row in values:
        k, f = row["pair_id"], row["field"]
        if f in fields[k] or row["status"] not in STATUS:
            raise ValueError("Повтор поля или неизвестный результат")
        fields[k][f] = dict(status=row["status"], left_discarded=bool(
            row["raw_A"] and not row["normalized_A"]), right_discarded=bool(
            row["raw_B"] and not row["normalized_B"]))
    if len(fields) != len(pairs) or len({p["pair_id"] for p in pairs}) != len(pairs):
        raise ValueError("Несовместимые таблицы пар")
    groups = defaultdict(list)
    for pair in pairs:
        record = fields[pair["pair_id"]]
        if set(record) != set(FIELDS):
            raise ValueError("Неполная строка сравнения")
        if pair["proposed_label"] == "duplicate":
            case = {"fields": record}
            groups["demo"].append(case)
            groups[pair["source_A"] + "_vs_" + pair["source_B"]].append(case)
            if pair["project_gold"] == "duplicate":
                groups["gold_subset"].append(case)
    return {key: totals(cases) for key, cases in groups.items()}


def build(out):
    pairs = read_csv("review_120.csv")
    stats = source_stats(pairs, read_csv("field_values_720.csv"))
    cards = json.loads((DATA / "snapshot.json").read_text(encoding="utf-8"))
    baseline = select_baseline(pairs, cards)
    repeated, rows, summary = compare_time(baseline)
    out.mkdir(parents=True, exist_ok=True)
    (out / "scenario_snapshot.json").write_text(
        json.dumps(repeated, ensure_ascii=False, indent=2), encoding="utf-8")
    csv_out(out / "scenario_fields.csv", rows)
    csv_out(out / "scenario_summary.csv", summary)
    csv_out(out / "scenario_edits.csv", [r for r in rows if r["raw_changed"]])
    csv_out(out / "source_comparison.csv", [
        dict(group=key, **s) for key, group in stats.items() for s in group])
    from src.dashboard.field_demo import render
    status = json.loads((DATA.parent / "dataset/recheck_status/summary.json").read_bytes())
    (out / "spb_fields.html").write_text(
        render(DATA, stats, summary, rows, status), encoding="utf-8")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "output/field_demo")
    args = parser.parse_args()
    result = build(args.out)
    print("Учебный сценарий K4-02", Counter(r["outcome"] for r in result))
    print(args.out / "spb_fields.html")
