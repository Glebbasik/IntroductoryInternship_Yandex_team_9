"""Adapter from the current matcher JSONL format to URL-based analyzer inputs."""

from .evaluate import evaluate, load_gold

MODEL_TO_GOLD = {
    "same_branch": "duplicate",
    "duplicate": "duplicate",
    "uncertain": "uncertain",
    "same_location": "duplicate",
    "different_branch": "different_branch",
    "different_company": "different_company",
    "unclear": "uncertain",
    None: None,
}


def decision_label(row):
    """Техническая ошибка не считается сомнением модели при оценке качества."""
    label = row["label"]
    if label not in MODEL_TO_GOLD:
        raise ValueError(f"Неизвестная метка модели: {label!r}")
    return None if row.get("error") else MODEL_TO_GOLD[label]


def _pair_key(row):
    return frozenset((row["left_id"], row["right_id"]))


def evaluate_matcher(
    gold_path,
    cards,
    requests,
    predictions=None,
    components=None,
    prompt_controls=(),
):
    """Use one matcher snapshot; leave gold URLs and expected labels unchanged.

    cards: complete output of scripts.run_candidates.load_cards.
    requests: all candidate request records, including nested left/right cards.
    predictions: current model decisions with numeric or URL IDs and original labels.
    components: optionally, lists of IDs from the same matcher snapshot.
    prompt_controls: pairs of URLs used to tune the prompt.
    """
    by_id, urls = {}, set()
    for card in cards:
        card_id, url = card["card_id"], card["url"]
        if not url or url in urls or card_id in by_id:
            raise ValueError(f"Неоднозначный ID или URL карточки: {card_id!r}, {url!r}")
        by_id[card_id] = card
        urls.add(url)
    gold = load_gold(gold_path, urls)

    def convert_pair(row):
        return {
            **row,
            "left_id": by_id[row["left_id"]]["url"],
            "right_id": by_id[row["right_id"]]["url"],
        }

    pairs = []
    for request in requests:
        for side in ("left", "right"):
            card = by_id[request[f"{side}_id"]]
            if request[side] != card:
                raise ValueError(
                    f"Данные карточки {card['card_id']} не совпадают с candidates.jsonl. "
                    "Заново сформируйте кандидатов для текущего набора."
                )
        pairs.append(convert_pair(request))

    decisions = None
    original = {}
    if predictions is not None:
        decisions = []
        for row in predictions:
            converted = convert_pair(row)
            converted["label"] = decision_label(row)
            decisions.append(converted)
            raw_answer = row.get("model_answer", row)
            original[_pair_key(converted)] = {
                "model_label": raw_answer["label"],
                "model_error": row.get("error"),
                "model_reason": raw_answer.get("reason"),
            }

    groups = None
    if components is not None:
        groups = []
        for group in components:
            ids = group["card_ids"] if isinstance(group, dict) else group
            groups.append([by_id[card_id]["url"] for card_id in ids])
    report = evaluate(gold, pairs, decisions, groups)
    # Сохраняем исходную модельную метку в диагностике, включая ошибки API.
    for field in ("errors", "ambiguous", "unanswered"):
        for record in report[field]:
            key = _pair_key(record)
            if key in original:
                record.update(original[key])

    tuning_keys = {frozenset(pair) for pair in prompt_controls}
    remaining_gold = [row for row in gold if _pair_key(row) not in tuning_keys]
    controls_count = len(gold) - len(remaining_gold)
    independent = evaluate(remaining_gold, pairs, decisions, groups)
    report["without_prompt_controls"] = {
        "excluded_gold_pairs": controls_count,
        "metrics": independent["metrics"],
        "counts": independent["counts"],
    }
    pending = sum(row.get("human_review_status") == "pending" for row in gold)
    if pending:
        required = sum(row.get("peer_review_required") == "true" for row in gold)
        report["annotation_note"] = (
            f"Предварительная разметка. Ожидают ручной проверки {pending} из {len(gold)} пар. "
            f"Для независимой проверки назначено пар — {required}."
        )
        if required and pending == len(gold):
            report["annotation_note"] += " Подтверждённых проверок пока нет."
    return report


def select_gold_requests(gold_path, requests):
    """Отобрать запросы только для gold, не меняя общий отбор кандидатов."""
    gold_keys = {_pair_key(row) for row in load_gold(gold_path)}
    return [
        row for row in requests
        if frozenset((row["left"]["url"], row["right"]["url"])) in gold_keys
    ]
