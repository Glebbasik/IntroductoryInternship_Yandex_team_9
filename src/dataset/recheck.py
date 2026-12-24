"""Выбор карточек и анализ повторных наблюдений в окне 10–14 календарных дней."""

import csv
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from src.dataset.snapshots import (
    load_dataset, publish_directory, stable_order, write_csv, write_json,
)

FIELDS = ("name", "address", "schedule", "services", "city", "own_domain")
FIRST = ("card_id", "source", "url", "baseline_date", "from_date", "to_date", *FIELDS)
SECOND = ("card_id", "source", "url", "checked_at", "status", "evidence", "reason", *FIELDS)
COMPARISON = (
    "card_id", "source", "url", "baseline_date", "checked_at", "days",
    "observation_status", "window_status", "evidence", "reason", "field", "before", "after", "result",
)
MOSCOW = ZoneInfo("Europe/Moscow")


def local_date(value):
    """ISO-дата/дата со временем или формат старой CSV dd.mm.yy."""
    if not value or not isinstance(value, str):
        raise ValueError("Нет даты наблюдения")
    value = value.strip()
    try:
        return date.fromisoformat(value)
    except ValueError:
        pass
    if "." in value and len(value) in (8, 10):
        return datetime.strptime(value, "%d.%m.%y" if len(value) == 8 else "%d.%m.%Y").date()
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is not None:
        return stamp.astimezone(MOSCOW).date()
    return stamp.date()


def _value(value):
    if isinstance(value, list):
        return " | ".join(map(str, value))
    return "" if value is None else str(value)


def _first_observation(card):
    raw = card["raw"]
    source = card.get("source")
    if not source or not card["url"].startswith(("http://", "https://")) or not raw.get("name"):
        return None
    try:
        captured = local_date(raw.get("scraped_at"))
    except ValueError:
        return None
    return {
        "card_id": card["card_id"], "source": source, "url": card["url"],
        "baseline_date": captured.isoformat(),
        "from_date": (captured + timedelta(days=10)).isoformat(),
        "to_date": (captured + timedelta(days=14)).isoformat(),
        **{field: _value(raw.get(field)) for field in FIELDS},
    }


def _window(today, first):
    if today < local_date(first["from_date"]):
        return "waiting"
    if today > local_date(first["to_date"]):
        return "expired"
    return "open"


def plan(source, output, *, size=25, seed=42, as_of):
    if not 20 <= size <= 30:
        raise ValueError("Для повторной проверки выберите от 20 до 30 карточек")
    cards, _ = load_dataset(source)
    by_source = defaultdict(deque)
    for card in stable_order(cards, seed):
        first = _first_observation(card)
        if first and local_date(first["baseline_date"]) <= as_of:
            by_source[first["source"]].append(first)
    available = sum(map(len, by_source.values()))
    selected = []
    for status in ("open", "waiting", "expired"):
        groups = [
            deque(row for row in group if _window(as_of, row) == status)
            for _, group in sorted(by_source.items())
        ]
        while len(selected) < size and any(groups):
            for group in groups:
                if group and len(selected) < size:
                    selected.append(group.popleft())
    template = [
        {key: row[key] for key in ("card_id", "source", "url")}
        for row in selected
    ]
    report = summarize(compare_rows(selected, [], as_of))
    report.update({
        "input": str(source), "as_of": as_of.isoformat(), "requested": size,
        "eligible": available, "seed": seed,
    })
    with publish_directory(output) as dest:
        write_csv(dest / "baseline.csv", FIRST, selected)
        write_csv(dest / "observations_template.csv", SECOND, template)
        write_json(dest / "plan.json", report)
    return report


def _index(rows):
    result = {}
    for row in rows:
        key = row["card_id"], row["source"]
        if not all(key) or key in result:
            raise ValueError(f"Повтор или пустой ключ карточки: {key}")
        result[key] = row
    return result


def _field_change(before, after):
    old, new = before.split(), after.split()
    if not old and not new:
        return "missing_both"
    if not old:
        return "filled"
    if not new:
        return "now_missing"
    return "same" if old == new else "changed"


def compare_rows(baseline, observations, as_of):
    first_by_key, last_by_key = _index(baseline), _index(observations)
    if last_by_key.keys() - first_by_key.keys():
        raise ValueError("В наблюдениях есть карточка вне исходного списка или с другим источником")
    rows = []
    for key, first in first_by_key.items():
        captured = local_date(first["baseline_date"])
        if captured > as_of:
            raise ValueError(f"Исходный снимок датирован будущим: {key}")
        if (local_date(first["from_date"]) - captured).days != 10 or (
            local_date(first["to_date"]) - captured
        ).days != 14:
            raise ValueError(f"Окно карточки должно начинаться через 10 и заканчиваться через 14 дней: {key}")
        last = last_by_key.get(key)
        status, window, days = "not_checked", _window(as_of, first), None
        if last:
            if last["url"] != first["url"]:
                raise ValueError(f"Повторная проверка должна использовать исходный URL: {key}")
            status = last["status"].strip()
            if status == "" and not any(last[field].strip() for field in SECOND[3:]):
                last = None
                status = "not_checked"
            elif status not in {"available", "unavailable", "error"}:
                raise ValueError(f"Неизвестный статус наблюдения: {key}")
        if last:
            checked = local_date(last["checked_at"])
            days = (checked - captured).days
            if checked > as_of or days < 0:
                raise ValueError(f"Дата проверки вне диапазона от исходного сбора до отчётной даты: {key}")
            if not last["evidence"].strip():
                raise ValueError(f"Укажите ссылку или файл с подтверждением наблюдения: {key}")
            if status != "available" and not last["reason"].strip():
                raise ValueError(f"Укажите причину недоступности или ошибки: {key}")
            window = "in_window" if 10 <= days <= 14 else "out_of_window"
        for field in FIELDS:
            before = first[field]
            after = last[field] if status == "available" else ""
            rows.append({
                **{name: first[name] for name in ("card_id", "source", "url", "baseline_date")},
                "checked_at": last["checked_at"] if last else "", "days": days,
                "observation_status": status, "window_status": window,
                "evidence": last["evidence"] if last else "", "reason": last["reason"] if last else "",
                "field": field, "before": before, "after": after,
                "result": _field_change(before, after) if status == "available" else status,
            })
    return rows


def summarize(rows):
    cards = {(row["card_id"], row["source"]): row for row in rows}
    valid = [r for r in cards.values() if r["window_status"] == "in_window"
             and r["observation_status"] in {"available", "unavailable"}]
    fields = defaultdict(Counter)
    for row in rows:
        if row["window_status"] == "in_window" and row["observation_status"] == "available":
            fields[row["field"]][row["result"]] += 1
    return {
        "selected": len(cards), "confirmed_in_window": len(valid),
        "available_in_window": sum(row["observation_status"] == "available" for row in valid),
        "unavailable_in_window": sum(row["observation_status"] == "unavailable" for row in valid),
        "statuses": dict(Counter(row["observation_status"] for row in cards.values())),
        "windows": dict(Counter(row["window_status"] for row in cards.values())),
        "field_counts_in_window": dict(fields),
    }


def _read_csv(path, columns):
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if not reader.fieldnames or not set(columns) <= set(reader.fieldnames):
            raise ValueError(f"Не хватает столбцов в {path}")
        rows = list(reader)
        if any(None in row or any(row[key] is None for key in columns) for row in rows):
            raise ValueError(f"В {path} есть строки с неверным количеством полей")
        return rows


def compare(baseline, observations, output, *, as_of):
    rows = compare_rows(_read_csv(baseline, FIRST), _read_csv(observations, SECOND), as_of)
    report = summarize(rows)
    report["as_of"] = as_of.isoformat()
    with publish_directory(output) as dest:
        write_csv(dest / "changes.csv", COMPARISON, rows)
        write_json(dest / "summary.json", report)
    return report
