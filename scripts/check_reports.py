"""Дополнительная проверка локальных отчётов в Chromium через Playwright."""

import argparse
import json
from pathlib import Path


def check_dashboard(page, root, case, accuracy, clean_accuracy):
    path = root / case / ("rebuilt.html" if case == "demo" else "report.html")
    page.goto(path.resolve().as_uri())
    status = "Неполный прогон" if case == "partial" else "Прогон завершён"
    assert page.inner_text("#status") == status
    page.click('[data-unit="share"]')
    assert "%" in page.inner_text("#bars")
    page.click('[data-unit="count"]')
    assert "%" not in page.inner_text("#bars")
    page.locator("#legend button").first.click()
    if case != "partial":
        assert accuracy in page.inner_text("#metrics")
        page.click('[data-scope="clean"]')
        assert clean_accuracy in page.inner_text("#metrics")
        if case == "extended":
            assert "Предварительная разметка" in page.inner_text("#metric-caption")
        page.click('[data-scope="all"]')
        assert accuracy in page.inner_text("#metrics")
    with page.expect_download() as info:
        page.click("#download")
    exported = json.loads(info.value.path().read_bytes())
    assert exported == json.loads(page.text_content("#snapshot"))
    if case == "spb":
        assert exported["summary"] == json.loads(Path("examples/spb/summary.json").read_bytes())
        assert exported["evaluation"] == json.loads(Path("examples/spb/matcher_report.json").read_bytes())
        page.click('[data-page="diagnostics"]')
        page.locator("#diagnostics summary").first.click()
        page.wait_for_selector("#diagnostics details[open] .split")
        return
    assert exported == json.loads((root / case / "dashboard_data.json").read_bytes())
    page.locator("#bars button").first.click()
    assert page.input_value("#pairs select") == "uncertain"
    if case == "partial":
        page.select_option("#pairs select", "not_classified")
        assert "из 292" in page.inner_text("#pairs .page")
        assert "292" in page.inner_text("#graph-stats")
        return
    page.select_option("#pairs select", "duplicate_edge")
    assert "из 12" in page.inner_text("#pairs .page")
    page.fill("#pairs input", "StarFitness")
    assert page.locator("#pairs details").count() == 1
    page.locator("#pairs summary").first.click()
    page.wait_for_selector("#pairs details[open] .split")
    page.fill("#pairs input", "missing-record-123")
    assert page.locator("#pairs .empty").count() == 1
    page.click('[data-page="groups"]')
    page.select_option("#groups select", "multi")
    assert "из 12" in page.inner_text("#groups .page")
    page.fill("#groups input", "StarFitness")
    page.locator("#groups summary").first.click()
    page.wait_for_selector("#groups details[open] .split")
    assert page.locator("#groups details[open] .split > *").count() == 2


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("output"))
    parser.add_argument("--chromium", help="Путь к установленному Chromium")
    args = parser.parse_args()
    errors = []
    with sync_playwright() as api:
        browser = api.chromium.launch(executable_path=args.chromium)
        print("Chromium", browser.version)
        context = browser.new_context(offline=True, accept_downloads=True)
        page = context.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        for case, before, after in [
            ("spb", "3 из 9", "3 из 7"), ("demo", "10 из 12", "7 из 9"),
            ("extended", "21 из 31", "18 из 28"), ("partial", None, None),
        ]:
            check_dashboard(page, args.root, case, before, after)
            print(case, "OK")
        fields = args.root / "field_demo" / "spb_fields.html"
        page.goto(fields.resolve().as_uri())
        assert page.locator("details").count() == 120
        assert "Учебный сценарий" in page.inner_text("body")
        page.pdf(path=str(fields.with_suffix(".pdf")), format="A4", print_background=True)
        page.fill("input", "P001")
        assert page.locator("details:visible").count() == 1
        page.locator("details:visible summary").click()
        assert "P001" in page.inner_text("details[open]")
        page.goto((args.root / "graph_impact" / "impact.html").resolve().as_uri())
        assert "Имитация ошибок" in page.inner_text("body")
        assert not errors, errors
        print("field_demo, graph_impact OK")
        browser.close()


if __name__ == "__main__":
    main()
