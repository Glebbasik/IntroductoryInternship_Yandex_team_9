"""Контрольный перебор и измерение отбора пар без запросов к модели."""

import gc
import re
import tracemalloc
from collections import Counter, defaultdict
from itertools import combinations
from math import comb
from random import Random
from statistics import median
from time import perf_counter_ns
from urllib.parse import urlsplit

from src.matcher.candidates import RULES, CandidatePair, _COMMON, _keys, _variants, build_pairs
from src.matcher.incremental import pair_id
from src.normalizer.domain import is_catalog_domain


def nested_samples(cards, sizes, seed, copies=1):
    """Фиксированные префиксы. Только для нагрузки повторяем профили с другими ID."""
    order = sorted(cards, key=lambda c: c["card_id"])
    if len(order) < 2 or len({c["card_id"] for c in order}) != len(order):
        raise ValueError("Нужны минимум две карточки с уникальными ID")
    if copies < 1 or any(n < 2 for n in sizes):
        raise ValueError("Размеры подвыборок должны быть ≥ 2, число копий ≥ 1")
    Random(seed).shuffle(order)
    n = len(order)
    for size in sorted({s for s in sizes if s < n} | {n}):
        yield "real", order[:size]
    if copies > 1:
        expanded = order.copy()
        for i in range(1, copies):
            expanded.extend({**c, "card_id": f"synthetic:{i}:{c['card_id']}"} for c in order)
        if len({c["card_id"] for c in expanded}) != len(expanded):
            raise ValueError("ID копии пересекается с исходными данными")
        yield "stress", expanded


def exhaustive(cards):
    """Проверить пересечение ключей каждой пары без материализации всех C(n, 2)."""
    indexed = sorted((card["card_id"], set(_keys(card))) for card in cards)
    result = []
    for (a, left), (b, right) in combinations(indexed, 2):
        if left.isdisjoint(right):
            continue
        matched = {key[0] for key in left & right}
        result.append(CandidatePair(left_id=a, right_id=b, reasons=[r for r in RULES if r in matched]))
    return result


def groups_for(cards):
    groups = defaultdict(set)
    for card in cards:
        for key in _keys(card):
            groups[key].add(card["card_id"])
    return groups


def _measure(method, cards, repeats):
    times = []
    for _ in range(repeats):
        gc.collect()
        start = perf_counter_ns()
        pairs = method(cards)
        times.append((perf_counter_ns() - start) / 1e6)
        del pairs

    # Профилирование памяти существенно замедляет перебор, поэтому запуск отдельный.
    gc.collect()
    tracemalloc.start()
    try:
        pairs = method(cards)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return pairs, round(median(times), 3), peak


def compare_selection(cards, repeats):
    """У обоих методов одинаковый вход и одинаковый отсортированный ответ."""
    all_pairs = comb(len(cards), 2)
    full, full_ms, full_peak = _measure(exhaustive, cards, repeats)
    selected, indexed_ms, indexed_peak = _measure(build_pairs, cards, repeats)
    if full != selected:
        raise ValueError("Перебор и build_pairs дали разные пары или причины")
    visits = sum(comb(len(ids), 2) for ids in groups_for(cards).values())
    return {
        "cards": len(cards), "full_checks": all_pairs, "group_visits": visits,
        "unique_candidates": len(selected), "repeat_visits": visits - len(selected),
        "reduction_pct": round(100 * (1 - len(selected) / all_pairs), 3),
        "full_ms": full_ms, "indexed_ms": indexed_ms,
        "full_peak_bytes": full_peak, "indexed_peak_bytes": indexed_peak,
    }, selected


def group_impact(cards, pairs, limit=10):
    """Сколько пар теряется без одного ключа или добавляется при его разрешении."""
    groups = groups_for(cards)
    frequency = Counter(pair for ids in groups.values() for pair in combinations(sorted(ids), 2))
    selected = {pair_id(p) for p in pairs}
    if selected != frequency.keys():
        raise ValueError("Группы не соответствуют результату build_pairs")

    excluded = defaultdict(set)
    for card in cards:
        host = urlsplit(card.get("url") or card["card_id"]).hostname
        if is_catalog_domain(host):
            excluded["catalog_url", host].add(card["card_id"])
        norm = card["norm"]
        for name in _variants(norm.get("name")):
            words = set(re.findall(r"[^\W_]+", name.partition(",")[0]))
            for city in _variants(norm.get("city")):
                for word in words & _COMMON:
                    excluded["common_word", city, word].add(card["card_id"])

    rows = []
    for rule in (*RULES, "catalog_url", "common_word"):
        actual = rule in RULES
        source = groups if actual else excluded
        keys = [k for k in source if k[0] == rule and len(source[k]) > 1]
        for key in sorted(keys, key=lambda k: (-len(source[k]), k))[:limit]:
            ids = source[key]
            possible = comb(len(ids), 2)
            if actual:
                delta = -sum(frequency[p] == 1 for p in combinations(sorted(ids), 2))
            else:
                delta = possible - sum(a in ids and b in ids for a, b in selected)
            rows.append({
                "rule": rule, "key": " / ".join(key[1:]), "cards": len(ids),
                "pairs_in_group": possible, "action": "remove" if actual else "add",
                "delta_candidates": delta, "result_candidates": len(selected) + delta,
            })
    return rows


def plot_selection(rows, path):
    """Две шкалы для реальных подвыборок. Импорт после всех замеров."""
    from matplotlib.figure import Figure

    real = [r for r in rows if r["sample"] == "real"]
    sizes = [r["cards"] for r in real]
    fig = Figure(figsize=(11, 4.5), dpi=140, facecolor="#f5f7fb")
    fig.subplots_adjust(left=.07, right=.97, top=.68, bottom=.16, wspace=.23)
    fig.text(.055, .88, "Стоимость отбора пар", size=19, weight="bold", color="#18243c")
    fig.text(.055, .80, f"Реальные карточки  ·  до {max(sizes):,} записей  ·  без Ollama".replace(",", " "),
             size=10, color="#475569")
    panels = [("ms", "Время, мс", 1), ("peak_bytes", "Пик памяти Python, МиБ", 2**20)]
    for ax, (field, title, scale) in zip(fig.subplots(1, 2), panels):
        ax.set_title(title, loc="left", size=12, weight="bold", color="#18243c", pad=10)
        for method, name, color in (("full", "Полный перебор", "#425cc7"), ("indexed", "По группам", "#b74716")):
            values = [r[f"{method}_{field}"] / scale for r in real]
            ax.plot(sizes, values, label=name, color=color, marker="o", markersize=4, linewidth=2)
        ax.set_xlabel("Карточки", color="#475569")
        ax.set_ylim(bottom=0)
        ax.set_facecolor("none")
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, colors="#475569", labelsize=9)
        ax.grid(axis="y", color="#dce1ed")
    fig.legend(*ax.get_legend_handles_labels(), loc="upper right", ncol=2, frameon=False,
               bbox_to_anchor=(.98, .94))
    fig.savefig(path)


def quality(gold, cards, pairs, decisions=None):
    """Полнота на всех доступных дублях, precision на предсказанных с известной меткой."""
    urls = {c["card_id"] for c in cards}
    known = {pair_id(r): r["expected_label"] for r in gold if set(pair_id(r)) <= urls}
    selected = {pair_id(p) for p in pairs}
    duplicates = {k for k, label in known.items() if label == "duplicate"}
    result = {
        "cards": len(cards), "gold_pairs": len(known),
        "ambiguous": sum(v == "uncertain" for v in known.values()),
        "gold_selected": len(known.keys() & selected),
        "recall_num": len(selected & duplicates), "recall_den": len(duplicates),
        "precision_num": None, "precision_den": None,
    }
    if decisions is not None:
        predicted = {pair_id(d) for d in decisions if d["label"] == "same_branch" and not d.get("error")}
        checked = {p for p in predicted & selected if known.get(p) not in (None, "uncertain")}
        result.update(precision_num=len(checked & duplicates), precision_den=len(checked))
    return result
