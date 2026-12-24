"""Измерить влияние единичных ошибок на граф сохранённого прогона без Ollama."""

import argparse
import json
from pathlib import Path

from scripts.run_matching import (
    DEFAULT_CSV, DEFAULT_GOLD, DEFAULT_OUTPUT, decode_jsonl, make_requests,
    pair_key, prepare_input, validate_decisions,
)
from src.analyzer import load_gold
from src.analyzer.matcher_output import evaluate_matcher
from src.dashboard.graph_impact import render_impact
from src.graph import build_graph
from src.matcher import build_pairs

# Выбираем конкретные размеченные пары по URL, независимо от порядка строк.
STAR = ("https://starfitclub.ru/", "https://2gis.ru/firm/70000001059508759")
GW = ("https://2gis.ru/firm/70000001007314278", "https://2gis.ru/firm/5348552841828993")
NORTH = ("https://2gis.ru/firm/70000001019198709", "https://2gis.ru/firm/70000001097020086")
NORTH_SITE = "https://www.sever-crossbox.ru/"


def membership(components):
    """Сравниваем состав групп, даже если минимальный ID не изменился."""
    groups = [tuple(group["card_ids"]) for group in components]
    return {node: group for group in groups for node in group}


def compare(cards, decisions, pair, replacement):
    """Меняем ровно одно решение. None имитирует отсутствие ответа."""
    key = frozenset(pair)
    if key not in decisions:
        raise ValueError(f"Нет исходного решения для пары {pair}")
    original = decisions[key]
    updated = dict(decisions)
    if original.get("error") or original["label"] == replacement:
        raise ValueError(f"В снимке нет исходного решения для замены: {pair}")
    if replacement is None:
        del updated[key]
    else:
        updated[key] = {"left_id": pair[0], "right_id": pair[1], "label": replacement}

    before = build_graph(cards, decisions.values())
    after = build_graph(cards, updated.values())
    old, new = membership(before.components), membership(after.components)
    if old.keys() != new.keys() or new.keys() != {card["card_id"] for card in cards}:
        raise ValueError("В эксперименте потерялись или добавились карточки")
    changed = sorted(node for node in old if old[node] != new[node])
    relevant = set(changed) | key

    def snapshot(graph, index):
        groups = sorted({index[node] for node in relevant})
        nodes = {node for group in groups for node in group}
        return {
            "component_count": len(graph.components),
            "groups": groups,
            "bans": [
                link for label in ("different_branch", "different_company")
                for link in graph.links[label] if pair_key(link) <= nodes
            ],
            "review": [row for row in graph.review if pair_key(row) <= nodes],
        }

    return {
        "pair": pair, "old_label": original["label"], "new_label": replacement,
        "before": snapshot(before, old), "after": snapshot(after, new),
        "affected_count": len(changed), "affected_ids": changed,
    }


def order_probe():
    """Проверить перестановку решений и смену приоритета при перенумерации."""
    def run(ids, reverse=False):
        cards = [{"card_id": value} for value in ids.values()]
        rows = [
            {"left_id": ids[a], "right_id": ids[b], "label": label}
            for a, b, label in [
                ("A", "B", "same_branch"), ("B", "C", "same_branch"),
                ("A", "C", "different_branch"),
            ]
        ]
        graph = build_graph(cards, reversed(rows) if reverse else rows)
        names = {value: name for name, value in ids.items()}
        return sorted(sorted(names[node] for node in g["card_ids"]) for g in graph.components)

    ids = {"A": 1, "B": 2, "C": 3}
    return {
        "original": run(ids), "reversed_input": run(ids, reverse=True),
        "reversed_ids": run({"A": 3, "B": 2, "C": 1}),
    }


def experiment(csv_path, decisions_path, gold_path):
    cards, _ = prepare_input(csv_path)
    pairs = build_pairs(cards)
    rows = validate_decisions(decode_jsonl(decisions_path.read_bytes()), cards, pairs)
    decisions = {pair_key(row): row for row in rows}
    by_id = {card["card_id"]: card for card in cards}
    gold = {pair_key(row): row for row in load_gold(gold_path, by_id)}
    for pair, expected in [(STAR, "duplicate"), (GW, "different_branch"), (NORTH, "different_company")]:
        key = frozenset(pair)
        if gold.get(key, {}).get("expected_label") != expected or key not in decisions:
            raise ValueError(f"В снимке нет нужного решения или изменилась разметка: {pair}")
    graph = build_graph(cards, rows)
    evaluation = evaluate_matcher(gold_path, cards, make_requests(cards, pairs), rows, graph.components)
    groups = membership(graph.components)
    if groups[STAR[0]] != groups[STAR[1]] or decisions[frozenset(STAR)]["label"] != "same_branch":
        raise ValueError("Для удаления связи StarFitness нужен снимок с подтверждённым дублем")
    if groups[GW[0]] == groups[GW[1]]:
        raise ValueError("Для ложного моста нужны два раздельных филиала GW Fitness")

    # В ОБЕИХ половинах этого опыта оставляем от адреса только улицу.
    # Нет явного номера дома и нет флага missing_address. Меняется лишь одно ребро.
    partial_id = GW[1]
    full = by_id[partial_id]["norm"]["address"]
    street, comma, _ = full.rpartition(",")
    if not comma or not street:
        raise ValueError("Пример GW Fitness требует исходного адреса с номером дома")
    partial = [
        {**c, "norm": {**c["norm"], "address": street}} if c["card_id"] == partial_id else c
        for c in cards
    ]
    simulations = {
        "false_bridge": compare(partial, decisions, GW, "same_branch"),
        "missing_duplicate": compare(cards, decisions, STAR, None),
        "address_guard": compare(cards, decisions, GW, "same_branch"),
        # Связь между сайтом и кафе противоречит запрету спортклуб — кафе.
        "ban_guard": compare(cards, decisions, (NORTH_SITE, NORTH[1]), "same_branch"),
    }
    simulations["false_bridge"]["address_override"] = {
        "card_id": partial_id, "original": full, "both_runs": street,
    }
    # Не подставляем другой снимок в объяснения конкретных примеров.
    for name in ("false_bridge", "missing_duplicate"):
        if not simulations[name]["affected_count"]:
            raise ValueError(f"На этом снимке сценарий {name} не изменяет группы")
    for name, reason in (("address_guard", "address_conflict"), ("ban_guard", "forbidden_pair")):
        case = simulations[name]
        if not any(pair_key(r) == frozenset(case["pair"]) and r["reason"] == reason
                   for r in case["after"]["review"]):
            raise ValueError(f"На этом снимке сценарий {name} не воспроизводит {reason}")
    relevant = {
        node for case in simulations.values() for stage in ("before", "after")
        for group in case[stage]["groups"] for node in group
    }
    return {
        "sources": {
            node: {"name": by_id[node]["raw"]["name"], "address": by_id[node]["norm"]["address"],
                   "source": by_id[node]["source"]}
            for node in sorted(relevant)
        },
        "observed": {
            "cards": len(cards), "decisions": len(rows), "components": len(graph.components),
            "gold_pairs": evaluation["counts"]["gold_pairs"],
            "metrics": evaluation["metrics"], "errors": evaluation["errors"],
            "address_conflicts": [r for r in graph.review if r["reason"] == "address_conflict"],
        },
        "simulations": simulations, "synthetic_order_test": order_probe(),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--decisions", type=Path, default=DEFAULT_OUTPUT / "decisions.jsonl")
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--output", type=Path, default=Path("output/graph_impact"))
    args = parser.parse_args(argv)
    result = experiment(args.csv, args.decisions, args.gold)
    args.output.mkdir(parents=True, exist_ok=True)
    target, html = args.output / "impact.json", args.output / "impact.html"
    for path in (target, html):
        if path.exists() and any(path.samefile(src) for src in (args.csv, args.decisions, args.gold)):
            parser.error("Нельзя перезаписать входной файл результатами эксперимента")
    page = render_impact(result)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    html.write_text(page, encoding="utf-8")
    print(f"Результаты и исходные ссылки в {target} и {html}")
    for name, case in result["simulations"].items():
        print(f"Имитация {name}: {case['before']['component_count']} → "
              f"{case['after']['component_count']} групп, затронуто карточек {case['affected_count']}")


if __name__ == "__main__":
    main()
