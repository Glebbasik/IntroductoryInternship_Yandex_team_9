"""Embed the shared color-scheme control in standalone HTML reports."""

from pathlib import Path

ASSETS = Path(__file__).parent


def add_theme(page: str, report: str) -> str:
    tag = f'<html lang="ru" data-report="{report}"'
    if tag in page:
        return page
    css = (ASSETS / "theme.css").read_text(encoding="utf-8")
    script = (ASSETS / "theme.js").read_text(encoding="utf-8")
    page = page.replace('<html lang="ru"', tag, 1)
    return page.replace("</style>", f"</style>\n<style>{css}</style>\n<script>{script}</script>", 1)
