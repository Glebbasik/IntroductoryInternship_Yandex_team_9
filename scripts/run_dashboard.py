"""Собрать автономный HTML из сводки или снимка общего пайплайна."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.dashboard.builder import write_dashboard


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def spb_snapshot(summary, evaluation):
    from final_dashboards.spb_1007.rebuild import reconstruct

    with TemporaryDirectory() as folder:
        snapshot, _, _, _ = reconstruct(Path(folder))
    expected = {**summary, "city": "Санкт-Петербург", "mode": "archive"}
    if snapshot["summary"] != expected or snapshot["evaluation"] != evaluation:
        raise ValueError("Сводка или оценка не совпадает с архивом Петербурга")
    return snapshot


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--summary", type=Path, help="Сводка одного прогона в JSON")
    source.add_argument("--data", type=Path, help="Готовый dashboard_data.json")
    parser.add_argument("--evaluation", type=Path, help="matcher_report.json того же прогона")
    parser.add_argument("--output", type=Path, help="Путь к HTML, по умолчанию report.html рядом с входом")
    args = parser.parse_args(argv)
    if args.data and args.evaluation:
        parser.error("Файл --data уже содержит результаты оценки")
    demo = not args.data and not args.summary
    if demo:
        if args.evaluation:
            parser.error("Укажите --summary для этой оценки")
        args.summary = Path("examples/spb/summary.json")
        args.evaluation = args.summary.with_name("matcher_report.json")

    source_path = args.data or args.summary
    output = args.output or source_path.with_name("report.html")
    if output.suffix.lower() != ".html":
        parser.error("Для --output укажите файл .html")
    for path in (source_path, args.evaluation):
        if path and (output.resolve() == path.resolve() or
                     (output.exists() and path.exists() and output.samefile(path))):
            parser.error("Выход совпадает со входным файлом")
    try:
        if args.data:
            snapshot = load_json(args.data)
        elif demo:
            snapshot = spb_snapshot(load_json(args.summary), load_json(args.evaluation))
        else:
            snapshot = {
                "summary": load_json(args.summary),
                "evaluation": load_json(args.evaluation) if args.evaluation else None,
            }
        write_dashboard(snapshot, output)
    except (OSError, TypeError, KeyError, ValueError) as exc:
        parser.error(f"Не удалось собрать отчёт. {exc}")
    print(f"HTML: {output}")


if __name__ == "__main__":
    main()
