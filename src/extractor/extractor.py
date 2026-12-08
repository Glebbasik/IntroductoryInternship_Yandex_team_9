import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from bs4 import BeautifulSoup


def _clean_text(value: str) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _extract_domain(page_url: str) -> str:
    if not page_url:
        return ""
    target = page_url if "://" in page_url else f"https://{page_url}"
    host = urlparse(target).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def _parse_json_ld(soup: BeautifulSoup) -> dict:
    found = {"name": "", "address": "", "hours": "", "services": []}

    for tag in soup.find_all("script", type="application/ld+json"):
        raw = tag.string or tag.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue

        nodes = data if isinstance(data, list) else [data]
        stack = list(nodes)

        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
                continue
            if not isinstance(node, dict):
                continue

            if "@graph" in node and isinstance(node["@graph"], list):
                stack.extend(node["@graph"])

            if not found["name"] and isinstance(node.get("name"), str):
                found["name"] = _clean_text(node["name"])

            addr = node.get("address")
            if not found["address"] and addr:
                if isinstance(addr, dict):
                    parts = [
                        _clean_text(addr.get("streetAddress", "")),
                        _clean_text(addr.get("addressLocality", "")),
                    ]
                    found["address"] = ", ".join(p for p in parts if p)
                elif isinstance(addr, str):
                    found["address"] = _clean_text(addr)

            hours = node.get("openingHours") or node.get("openingHoursSpecification")
            if not found["hours"] and hours:
                if isinstance(hours, list):
                    parts = []
                    for item in hours:
                        if isinstance(item, str):
                            parts.append(_clean_text(item))
                        elif isinstance(item, dict):
                            days = item.get("dayOfWeek", "")
                            if isinstance(days, list):
                                days = ", ".join(_clean_text(d) for d in days if d)
                            opens = _clean_text(item.get("opens", ""))
                            closes = _clean_text(item.get("closes", ""))
                            line = " ".join(x for x in [str(days), f"{opens}-{closes}".strip("-")] if x)
                            if line:
                                parts.append(line)
                    found["hours"] = "; ".join(parts)
                else:
                    found["hours"] = _clean_text(str(hours))

    return found


def extract_from_html(
    html: str,
    page_url: str,
    city: str = "",
    fallback_domain: str = "",
    fallback_name: str = "",
    source: str = "official_website",
) -> dict:
    collected_date = datetime.now(timezone.utc).strftime("%d.%m.%y")
    domain = _extract_domain(page_url) or _extract_domain(fallback_domain)

    if not html:
        return {
            "название": fallback_name,
            "собственный домен": domain,
            "адрес точки": "",
            "город": _clean_text(city),
            "график": "",
            "услуги": "",
            "URL": page_url,
            "дата": collected_date,
            "источник": source,
        }

    soup = BeautifulSoup(html, "html.parser")
    ld = _parse_json_ld(soup)

    name = ld["name"]
    if not name:
        og_site = soup.find("meta", attrs={"property": "og:site_name"})
        if og_site and og_site.get("content"):
            name = _clean_text(og_site["content"])
    if not name and soup.title and soup.title.string:
        name = _clean_text(soup.title.string).split("|")[0].split("—")[0].strip()
    if not name:
        name = _clean_text(fallback_name)

    address = ld["address"]
    schedule = ld["hours"]

    text = _clean_text(soup.get_text(" ", strip=True))

    if not schedule:
        match_hours = re.search(
            r"(?:пн[-–]вс|пн[-–]сб|ежедневно|график работы|часы работы|режим работы)[^.;\n]{0,70}",
            text,
            flags=re.IGNORECASE,
        )
        if match_hours:
            schedule = _clean_text(match_hours.group(0))

    if not address:
        match_addr = re.search(
            r"(?:ул\.?|улица|пр\.?|проспект|наб\.?|ш\.?|шоссе|пер\.?|переулок)\s+[А-Яа-яЁёA-Za-z0-9\- ]{2,40}?,?\s*(?:д\.?|дом)\s*\d+[А-Яа-яA-Za-z0-9/\-]*",
            text,
        )
        if match_addr:
            address = _clean_text(match_addr.group(0))

    services = []
    for item in soup.select("ul li, .services li, .uslugi li"):
        label = _clean_text(item.get_text(" ", strip=True))
        if 3 <= len(label) <= 45 and not re.search(r"http|@|\+7|cookie|войти|корзина", label, re.I):
            if label not in services:
                services.append(label)
        if len(services) >= 12:
            break

    return {
        "название": name,
        "собственный домен": domain,
        "адрес точки": address,
        "город": _clean_text(city),
        "график": schedule,
        "услуги": ", ".join(services),
        "URL": page_url,
        "дата": collected_date,
        "источник": source,
    }