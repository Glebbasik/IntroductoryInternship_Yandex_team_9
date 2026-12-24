"""Build a portable dashboard from one matching run. No third-party dependencies."""

import json
import math
import os
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from .theme import add_theme

ASSETS = Path(__file__).parent
LABELS = ("same_branch", "different_branch", "different_company", "uncertain")


def build_snapshot(cards, pairs, decisions, components, review, unverified, evaluation,
                   *, mode, seconds=None):
    """Use the validated, in-memory decisions, including a possible partial run."""
    successful = [row for row in decisions if not row.get("error") and row["label"]]
    models = sorted({row["model"] for row in decisions if row.get("model")})
    graph_pairs = {
        frozenset((row["left_id"], row["right_id"]))
        for row in review if row["origin"] == "graph"
    }
    summary = {
        "status": "partial" if unverified else "complete",
        "mode": mode,
        "model": ", ".join(models) or None,
        "cards": len(cards),
        "sources": dict(Counter(card.get("source") or "unknown" for card in cards)),
        "candidate_pairs": len(pairs),
        "model_errors": sum(bool(row.get("error")) for row in decisions),
        "decisions_after_address_checks": dict(Counter(row["label"] for row in successful)),
        "components": len(components),
        "singletons": sum(len(group["card_ids"]) == 1 for group in components),
        "graph_review_pairs": len(graph_pairs),
        "seconds_through_graph_this_run": seconds,
    }
    if evaluation:
        summary["gold_available"] = evaluation["counts"]["gold_pairs"]

    compact_cards = []
    for card in cards:
        raw = card["raw"]
        compact_cards.append({
            "id": card["card_id"], "url": card["url"], "source": card.get("source"),
            "name": raw.get("name") or card["norm"].get("name"),
            "address": raw.get("address") or card["norm"].get("address"),
            "flags": card.get("flags", []),
        })
    return {
        "summary": summary, "evaluation": evaluation,
        "details": {
            "cards": compact_cards, "pairs": pairs, "decisions": decisions,
            "components": components, "review": review, "unverified": unverified,
        },
    }


def validate_snapshot(snapshot):
    """Reject mismatched summary/evaluation files before replacing an existing report."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("summary"), dict):
        raise ValueError("Ожидается объект с полем summary")
    summary = snapshot["summary"]
    for name in ("cards", "candidate_pairs", "components", "singletons", "model_errors",
                 "graph_review_pairs"):
        if type(summary.get(name)) is not int or summary[name] < 0:
            raise ValueError(f"Ожидается целое неотрицательное число в поле {name}")
    for name in ("sources", "decisions_after_address_checks"):
        values = summary.get(name)
        if not isinstance(values, dict) or any(type(n) is not int or n < 0 for n in values.values()):
            raise ValueError(f"Некорректные счётчики в поле {name}")
    if sum(summary["sources"].values()) != summary["cards"]:
        raise ValueError("Сумма по источникам отличается от числа карточек")
    if not summary["singletons"] <= summary["components"] <= summary["cards"]:
        raise ValueError("Некорректное число компонент")
    counts = summary["decisions_after_address_checks"]
    if set(counts) - set(LABELS):
        raise ValueError("Неизвестная метка классификации")
    total = summary["candidate_pairs"]
    answered = sum(counts.values())
    if answered + summary["model_errors"] > total:
        raise ValueError("Число ответов и ошибок превышает число кандидатов")
    if summary.get("status") == "complete" and answered != total:
        raise ValueError("В полном прогоне должны быть ответы на все пары")
    seconds = summary.get("seconds_through_graph_this_run")
    if seconds is not None and not (isinstance(seconds, (int, float))
                                    and math.isfinite(seconds) and seconds >= 0):
        raise ValueError("Некорректное время прогона")
    evaluation = snapshot.get("evaluation")
    if evaluation is not None:
        if evaluation["counts"]["candidate_pairs"] != total:
            raise ValueError("Число пар в сводке и отчёте анализатора различается")
        gold_count = evaluation["counts"]["gold_pairs"]
        if summary.get("gold_available", gold_count) != gold_count:
            raise ValueError("Размер эталона в сводке и отчёте анализатора различается")
        for section in (evaluation, evaluation.get("without_prompt_controls")):
            if section is not None:
                for item in section["metrics"].values():
                    if not 0 <= item["numerator"] <= item["denominator"]:
                        raise ValueError("Некорректная доля в результатах оценки")
    details = snapshot.get("details")
    if details is not None:
        if len(details["cards"]) != summary["cards"] or len(details["pairs"]) != total:
            raise ValueError("Детализация не соответствует сводке")
        if len(details["components"]) != summary["components"] or len(details["unverified"]) != total - answered:
            raise ValueError("Проверьте компоненты и непроверенные пары")


def _publish(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8")
    try:
        with temp:
            temp.write(content)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def write_dashboard(snapshot, html_path, data_path=None):
    validate_snapshot(snapshot)
    payload = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    template = (ASSETS / "dashboard.html").read_text(encoding="utf-8")
    page = template.replace("/* STYLE */", (ASSETS / "dashboard.css").read_text(encoding="utf-8"))
    page = page.replace("/* SCRIPT */", (ASSETS / "dashboard.js").read_text(encoding="utf-8"))
    page = add_theme(page, "matching")
    # Embedded JSON is data. A card containing </script> must not close the element.
    page = page.replace("<!-- SNAPSHOT -->", payload.replace("<", r"\u003c"))
    if data_path is not None:
        _publish(Path(data_path), payload + "\n")
    _publish(Path(html_path), page)
