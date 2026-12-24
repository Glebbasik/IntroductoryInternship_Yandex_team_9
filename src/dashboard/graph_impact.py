"""Автономная страница экспериментов с графом для показа и печати."""

from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from .theme import add_theme


def _link(url, text):
    label = escape(text)
    if urlsplit(url).scheme not in {"https", "http"}:
        return label
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{label}</a>'


def _scenario(key, case, sources):
    titles = {
        "false_bridge": "GW Fitness · ложный мост",
        "missing_duplicate": "StarFitness · пропущенный дубль",
        "address_guard": "GW Fitness · проверка адресов",
        "ban_guard": "«Север» · запрет объединения",
    }
    descriptions = {
        "missing_duplicate": "Убрали ответ для сайта и карточки 2ГИС. Другого пути между ними нет.",
        "address_guard": "Повторили попытку с полным адресом. Граф отклонил ребро из-за разных адресов.",
        "ban_guard": "Предложили объединить сайт и кафе. В группе сайта уже есть спортклуб, "
                     "для которого явно запрещено объединение с кафе.",
    }
    if key == "false_bridge":
        street = escape(case["address_override"]["both_runs"])
        description = (
            f"В обоих расчётах у одного клуба оставили только «{street}» без номера дома. "
            "Проверка адреса не распознала конфликт. Ложная связь присоединила к группе ещё один клуб."
        )
    else:
        description = descriptions[key]

    # Одинаковые буквы до и после. A и B всегда концы изменяемого ребра.
    ids = list(case["pair"])
    for stage in ("before", "after"):
        for group in case[stage]["groups"]:
            ids.extend(node for node in group if node not in ids)
    names = {node: chr(65 + i) for i, node in enumerate(ids)}

    def diagram(stage):
        return "".join(
            '<span class="group">' + " ".join(
                f'<b>{names[node]}</b>' for node in sorted(group, key=names.get)
            ) + "</span>" for group in stage["groups"]
        )

    legend = []
    for node in ids:
        card = sources[node]
        name = (card["name"] or "").split("|")[0].strip()
        if node == case.get("address_override", {}).get("card_id"):
            name = case["address_override"]["both_runs"]
        elif card["source"] == "official_website":
            name = urlsplit(node).hostname or name
        elif key != "ban_guard":
            name = card["address"] or name
        legend.append(_link(node, f'{names[node]} · {name}'))
    before, after = case["before"], case["after"]
    change = escape(case["old_label"]) + " → " + escape(case["new_label"] or "нет ответа")
    return f"""<article>
    <div class="head"><h3>{titles[key]}</h3><span>Затронуто карточек <strong>{case["affected_count"]}</strong></span></div>
    <small>A–B · {change}</small>
    <div class="diagram">{diagram(before)}<em>→</em>{diagram(after)}
    <small>Групп во всей выборке &nbsp; {before["component_count"]} → {after["component_count"]}</small></div>
    <p>{description}</p><div class="links">{"".join(legend)}</div></article>"""


def render_impact(result):
    observed = result["observed"]
    metrics = observed["metrics"]
    errors = "".join(
        "<li>" + escape(row["reason"]) + " " + _link(row["left_id"], row["expected"]) +
        " → " + _link(row["right_id"], row["actual"]) + "</li>"
        for row in observed["errors"]
    )
    tests = "".join(_scenario(key, case, result["sources"])
                    for key, case in result["simulations"].items())
    order = result["synthetic_order_test"]

    def groups(key):
        return " ".join("[" + ", ".join(group) + "]" for group in order[key])

    css = Path(__file__).with_name("graph_impact.css").read_text(encoding="utf-8")
    page = f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Как одна связь меняет граф филиалов</title><style>{css}</style>
<main><header>КЕЙС 04 &nbsp; / &nbsp; КОМАНДА 9</header>
<h1>Как одна связь меняет граф филиалов</h1>
<section><h2>Исходный прогон</h2>
<p>Карточек {observed["cards"]} · решений {observed["decisions"]} · компонент {observed["components"]} ·
пар в ручной разметке {observed["gold_pairs"]}.</p>
<div class="metrics"><div>Ложные объединения<b>{metrics["false_merges"]["display"]}</b></div>
<div>Пропущенные дубли<b>{metrics["missed_duplicates"]["display"]}</b></div>
<div>Точность классификации<b>{metrics["classification_accuracy"]["display"]}</b></div></div>
<p>Расхождения с эталоном. Неоднозначные примеры исключены из расчёта точности.</p>
<ul>{errors or "<li>Расхождений нет</li>"}</ul></section>
<h2>Имитация ошибок</h2>
<p>Каждый опыт меняет одно решение A–B. В одной рамке находятся карточки одной группы.
Затронуты все карточки, у которых изменился состав группы. Ссылки ведут к источникам.</p>
<div class="grid">{tests}</div>
<section><h2>Синтетический тест порядка</h2>
<p>Для A–B и B–C предложено совпадение, для A–C действует запрет.
Исходный результат <b>{groups("original")}</b>, после перестановки строк
<b>{groups("reversed_input")}</b>. При обратной нумерации ID получается
<b>{groups("reversed_ids")}</b>. Первое допустимое ребро определяется сортировкой ID.</p></section>
</main></html>"""
    return add_theme(page, "graph")
