import json
from collections import Counter

import pytest

from scripts.run_field_demo import (
    DATA, build, compare_time, read_csv, select_baseline, make_example, source_stats,
)


def test_one_snapshot_per_source_url():
    cards = json.loads((DATA / "snapshot.json").read_text(encoding="utf-8"))
    before = [dict(c) for c in cards]
    selected = select_baseline(read_csv("review_120.csv"), cards)
    assert Counter(c["source"] for c in selected) == {"2gis": 18, "official_website": 6}
    repeated, rows, summary = compare_time(selected)
    assert cards == before
    assert len({(c["url"], c["source"]) for c in repeated}) == 24
    assert all(c["is_example"] and c["date"] == "23.12.2026" for c in repeated)
    assert len(rows) == 144
    assert Counter(r["outcome"] for r in rows) == {
        "stable": 136, "changed": 2, "appeared": 1, "both_missing": 5}
    assert [r["field"] for r in rows if r["raw_changed"] and r["outcome"] == "stable"] == ["name"]
    assert sum(r["comparable"] for r in summary) == 138


def test_reject_ambiguous_snapshot_and_wrong_date():
    with pytest.raises(ValueError):
        make_example({"date": "23.12.2026"})
    rows = read_csv("review_120.csv")
    cards = json.loads((DATA / "snapshot.json").read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        select_baseline(rows, cards + cards)


def test_source_totals():
    pairs = read_csv("review_120.csv")
    values = read_csv("field_values_720.csv")
    assert len(values) == 6 * len(pairs) == 720
    stats = source_stats(pairs, values)
    for group, n in {"demo": 20, "gold_subset": 5, "official_website_vs_2gis": 6,
                     "yandex_maps_vs_2gis": 14}.items():
        assert all(r["total"] == n for r in stats[group])
    assert [r["match"] for r in stats["demo"]] == [19, 19, 13, 4, 15, 15]


def test_demo_report(tmp_path):
    build(tmp_path)
    html = (tmp_path / "spb_fields.html").read_text(encoding="utf-8")
    assert "98,6%" in html and "Учебный сценарий" in html
    assert "на 24.12.2026 подтверждено в срок 0 из 25 проверок" in html
    assert "второго участника" not in html and "{{" not in html
    assert html.count("<details>") == 120
    assert html.count("<footer>") == 16
