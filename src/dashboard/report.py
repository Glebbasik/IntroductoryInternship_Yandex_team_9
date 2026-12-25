"""Static Markdown dashboard. No network or model calls."""

from html import escape
from urllib.parse import urlsplit


def cell(value):
    return escape(str(value if value is not None else "—")).replace("|", r"\|").replace("\n", " ").replace("\r", " ")


def link(url):
    if url and urlsplit(url).scheme in {"http", "https"}:
        safe = str(url).replace(" ", "%20").replace("(", "%28").replace(")", "%29")
        return f"[карточка]({safe})"
    return cell(url)


def key(row):
    return frozenset((row["left_id"], row["right_id"]))


def render_report(cards, pairs, decisions, components, review, unverified, issues, source, gold, evaluation):
    by_id = {card["card_id"]: card for card in cards}
    by_url = {card["url"]: card["card_id"] for card in cards}
    answers = {key(row): row for row in decisions}
    candidates = {key(row): row for row in pairs}
    component_of = {
        card_id: component["component_id"]
        for component in components for card_id in component["card_ids"]
    }
    review_by_pair = {}
    for row in review:
        review_by_pair.setdefault(key(row), []).append(row)
    checked = sum(row["label"] is not None and not row.get("error") for row in decisions)
    count_singles = sum(len(c["card_ids"]) == 1 for c in components)

    def card_line(card_id):
        card = by_id[card_id]
        raw = card["raw"]
        return (
            f"{cell(raw.get('name') or card['norm'].get('name'))} | "
            f"{cell(raw.get('address') or card['norm'].get('address'))} | "
            f"{cell(card.get('source'))} | {link(card['url'])}"
        )

    def pair_name(card_id):
        c = by_id[card_id]
        return f"{cell(c['raw'].get('name') or c['norm'].get('name'))} ({link(c['url'])})"

    def explanation(left, right):
        pair = frozenset((left, right))
        request = candidates.get(pair)
        decision = answers.get(pair)
        same = component_of[left] == component_of[right]
        reasons = ", ".join(request.get("reasons", [])) if request else "не отобрана"
        label = decision["label"] if decision and decision["label"] is not None and not decision.get("error") else "нет ответа"
        notes = [
            f"{r['reason']}" + (f"; запрет: {r['blocked_by']}" if r.get("blocked_by") else "")
            for r in review_by_pair.get(pair, [])
        ]
        model_reason = decision.get("reason") if decision else None
        original = decision.get("model_answer") if decision else None
        return (
            f"Отбор: {cell(reasons)}; модель: {cell(label)}; "
            f"итог: {'одна компонента' if same else 'разные компоненты'}"
            + (f"; объяснение: {cell(model_reason)}" if model_reason else "")
            + (f"; исходная метка: {cell(original.get('label'))}" if original else "")
            + (f"; проверка: {cell('; '.join(notes))}" if notes else "")
        )

    lines = [
        "# Результаты сопоставления филиалов", "",
        f"**Источник ответов:** {cell(source)}", "",
        "| Показатель | Значение |", "|---|---:|",
        f"| Карточки | {len(cards)} |",
        f"| Кандидаты | {len(pairs)} |",
        f"| Ответы модели | {checked} |",
        f"| Технические ошибки | {sum(bool(row.get('error')) for row in decisions)} |",
        f"| Компоненты | {len(components)} |",
        f"| Одиночные карточки | {count_singles} |",
        f"| Спорные пары (уникальные) | {len(review_by_pair)} |",
        f"| Непроверенные пары | {len(unverified)} |",
        f"| Записи журнала качества | {len(issues)} |", "",
        "## Группы карточек", "",
    ]
    for component in components:
        lines.extend([
            f"### Филиал {cell(component['component_id'])} (карточек: {len(component['card_ids'])})",
            "", "| Название | Адрес | Источник | Ссылка |",
            "|---|---|---|---|",
        ])
        lines.extend(f"| {card_line(card_id)} |" for card_id in component["card_ids"])
        lines.append("")

    lines.extend(["## Демонстрационные примеры", ""])
    examples = [
        ("Подтверждённый разметкой дубль", "duplicate"),
        ("Разные филиалы одной сети", "different_branch"),
        ("Спорная пара", "uncertain"),
    ]
    for title, label in examples:
        matching = [r for r in gold if r["expected_label"] == label]
        # Prefer examples whose model and graph agree with the known gold.
        def preference(row):
            a, b = by_url[row["left_id"]], by_url[row["right_id"]]
            model = answers.get(frozenset((a, b)), {}).get("label")
            same = component_of[a] == component_of[b]
            expected = {"duplicate": "same_branch", "different_branch": "different_branch"}.get(label)
            return 0 if expected == model and same == (label == "duplicate") else 1

        # For a partial replay, do not hide an actual uncertain answer behind
        # an annotated pair that was not classified in this demonstration.
        if label == "uncertain" and any(
            answers.get(key(row), {}).get("label") == "uncertain"
            and not answers.get(key(row), {}).get("error") for row in review
        ):
            matching = [
                row for row in matching
                if answers.get(frozenset((by_url[row["left_id"]], by_url[row["right_id"]])), {}).get("label")
                is not None
                and not answers.get(frozenset((by_url[row["left_id"]], by_url[row["right_id"]])), {}).get("error")
            ]
        lines.extend([f"### {title}", ""])
        if matching:
            row = min(matching, key=preference)
            left, right = by_url[row["left_id"]], by_url[row["right_id"]]
            lines.extend([
                f"- {pair_name(left)}",
                f"- {pair_name(right)}",
                f"- Эталон: {cell(label)} — {cell(row['reason'])}",
                f"- {explanation(left, right)}", "",
            ])
        elif label == "uncertain" and review:
            row = next(
                (r for r in review if answers.get(key(r), {}).get("label") == "uncertain"
                 and not answers.get(key(r), {}).get("error")),
                review[0],
            )
            left, right = row["left_id"], row["right_id"]
            lines.extend([
                f"- {pair_name(left)}", f"- {pair_name(right)}",
                "- Кандидат на ручную проверку; эталонной метки нет.",
                f"- {explanation(left, right)}", "",
            ])
        else:
            lines.extend(["Нет подтверждённого эталонной разметкой примера.", ""])

    lines.extend(["## Решения и конфликты", ""])
    for row in decisions:
        left, right = row["left_id"], row["right_id"]
        lines.append(f"- {pair_name(left)} ↔ {pair_name(right)}: {explanation(left, right)}")
        if row.get("error"):
            lines.append(f"  Ошибка: {cell(row['error'])}")
    if not decisions:
        lines.append("Нет решений.")
    lines.append("")

    lines.extend(["## Спорные пары", ""])
    for row in review:
        left, right = row["left_id"], row["right_id"]
        lines.append(
            f"- {pair_name(left)} ↔ {pair_name(right)}: "
            f"{cell(row['origin'])}, {cell(row['reason'])}"
        )
        if row.get("blocked_by"):
            block = row["blocked_by"]
            lines.append(
                f"  Запрет: {pair_name(block['left_id'])} ↔ "
                f"{pair_name(block['right_id'])}; {cell(block['label'])}"
            )
    if not review:
        lines.append("Нет записей.")
    lines.extend(["", "## Непроверенные пары", ""])
    for row in unverified:
        lines.append(
            f"- {pair_name(row['left_id'])} ↔ {pair_name(row['right_id'])}: "
            f"{cell(row['reason'])}"
            + (f" — {cell(row['error'])}" if row.get("error") else "")
        )
    if not unverified:
        lines.append("Все кандидаты получили ответы.")

    lines.extend(["", "## Оценка качества", ""])
    if evaluation is None:
        lines.append("Эталонная разметка не передана.")
    else:
        if evaluation.get("annotation_note"):
            lines.extend([f"> **{cell(evaluation['annotation_note'])}**", ""])
        titles = {
            "duplicate_candidate_recall": "Полнота отбора дублей",
            "classification_accuracy": "Точность классификации",
            "uncertain_answers": "Неопределённые ответы",
            "false_merges": "Ложные объединения",
            "missed_duplicates": "Пропущенные дубли",
        }
        lines.extend(["| Метрика | Значение |", "|---|---|"])
        for name, result in evaluation["metrics"].items():
            lines.append(f"| {titles[name]} | {cell(result['display'])} |")
        lines.extend(["", "### Ошибки на эталоне", ""])
        for row in evaluation["errors"]:
            lines.append(
                f"- {link(row['left_id'])} ↔ {link(row['right_id'])}: "
                f"{cell(row['stage'])}; ожидалось {cell(row['expected'])}, "
                f"получено {cell(row['actual'])}."
            )
        if not evaluation["errors"]:
            lines.append("Подтверждённых ошибок на проверенных парах нет.")
        if "without_prompt_controls" in evaluation:
            separate = evaluation["without_prompt_controls"]
            lines.extend([
                "", f"### Без {separate['excluded_gold_pairs']} пар настройки промпта", "",
                "| Метрика | Значение |", "|---|---|",
            ])
            for name, result in separate["metrics"].items():
                lines.append(f"| {titles[name]} | {cell(result['display'])} |")
    return "\n".join(lines) + "\n"
