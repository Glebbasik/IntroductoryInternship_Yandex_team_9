"""HTML-отчёт для фиксированной учебной выборки Санкт-Петербурга."""
from datetime import date
from html import escape

from src.analyzer.field_comparison import FIELDS

from .theme import add_theme


def grid(rows, fields, titles):
    header = "<tr><th>Поле</th>" + "".join(f"<th>{s}</th>" for s in titles) + "</tr>"
    body = []
    for row in rows:
        cells = "".join(f"<td>{int(row[k])}</td>" for k in fields)
        body.append(f"<tr><td>{escape(FIELDS[row['field']])}</td>{cells}</tr>")
    return '<table class="numbers">' + header + "".join(body) + "</table>"


def render(data, stats, summary, rows, status):
    html = add_theme((data / "report_template.html").read_text(encoding="utf-8"), "fields")
    checked = status["confirmed_in_window"]
    selected = status["selected"]
    if type(checked) is not int or type(selected) is not int or not 0 <= checked <= selected:
        raise ValueError("Некорректные счётчики фактической повторной проверки")
    as_of = date.fromisoformat(status["as_of"]).strftime("%d.%m.%Y")
    html = html.replace("{{recheck_status}}", (
        f"В отдельном плане на {as_of} подтверждено в срок {checked} из {selected} проверок."
    ))
    keys = ("total", "comparable", "match", "different", "left_missing",
            "right_missing", "both_missing")
    names = ("Пар", "Сравнимы", "Совпали", "Различны", "Нет А", "Нет Б", "Нет обоих")
    for group in ("demo", "official_website_vs_2gis", "yandex_maps_vs_2gis"):
        html = html.replace("{{" + group + "}}", grid(stats[group], keys, names))
    timeline = grid(summary, ("cards", "comparable", "stable", "changed",
                              "appeared", "disappeared", "both_missing"),
                    ("Карт.", "Сравнимы", "Без правок", "Изменено",
                     "Появилось", "Исчезло", "Нет обоих"))
    stable = sum(x["stable"] for x in summary)
    comparable = sum(x["comparable"] for x in summary)
    pct = f"{100 * stable / comparable:.1f}".replace(".", ",")
    note = (f'<div class="note"><b>Без изменений после нормализации — {pct}%.</b> '
            f'Из {len(rows)} проверок в {comparable} случаях оба значения заполнены. '
            f'Из них {stable} совпали. В двух случаях изменилось содержание поля, '
            'в одном появилось новое значение. Ещё пять полей пусты в обоих срезах.</div>')
    return html.replace("{{timeline}}", timeline).replace("{{counts}}", note)
