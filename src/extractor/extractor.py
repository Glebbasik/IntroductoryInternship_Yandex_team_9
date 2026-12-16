import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from src.collector.twogis import build_twogis_cards

logger = logging.getLogger(__name__)


def build_card_key(company_id: str, source: str, url: str) -> str:
    """Build a stable key from the organization, source, and source-card URL."""
    identity = "\0".join([company_id, source, url]).encode("utf-8")
    return hashlib.sha256(identity).hexdigest()


CATALOG_DOMAINS = frozenset(
    {
        "2gis.ru",
        "2gis.com",
        "yandex.ru",
        "yandex.com",
        "ya.ru",
        "zoon.ru",
        "zoon.com",
        "vk.com",
        "vk.ru",
        "ok.ru",
        "t.me",
        "telegram.me",
        "telegram.org",
        "wa.me",
        "whatsapp.com",
        "instagram.com",
        "facebook.com",
        "fb.com",
        "youtube.com",
        "youtu.be",
        "google.com",
        "tripadvisor.com",
        "tripadvisor.ru",
        "yell.ru",
        "flamp.ru",
    }
)


@dataclass
class ExtractedCard:
    company_id: str
    source: str
    raw_file: str
    name: str
    own_domain: str | None
    address: str
    city: str
    schedule: str
    services: str
    url: str
    scraped_at: datetime


def normalize_domain(value: str | None) -> str:
    if not value:
        return ""
    target = value.strip()
    if not target:
        return ""
    if "://" not in target:
        target = f"https://{target}"
    host = urlparse(target).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def is_catalog_domain(domain: str | None) -> bool:
    if not domain:
        return False
    host = domain.lower()
    return any(host == cat or host.endswith(f".{cat}") for cat in CATALOG_DOMAINS)


def resolve_own_domain(extracted_domain: str | None, fallback_domain: str | None) -> str | None:
    candidate = normalize_domain(extracted_domain)
    if candidate and not is_catalog_domain(candidate):
        return candidate

    fallback = normalize_domain(fallback_domain)
    if fallback and not is_catalog_domain(fallback):
        logger.debug(
            "Домен '%s' заменён на домен компании '%s'", candidate or extracted_domain, fallback
        )
        return fallback

    if candidate or fallback:
        logger.warning(
            "Отброшен домен каталога '%s' (нет собственного домена компании)", candidate or fallback
        )
    return None


def parse_scraped_at(fetched_at: str | None) -> datetime:
    if fetched_at:
        try:
            parsed = datetime.fromisoformat(fetched_at)
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed
        except (TypeError, ValueError):
            logger.warning(
                "Некорректный формат fetched_at='%s', используется текущее время UTC",
                fetched_at,
            )
    return datetime.now(timezone.utc)


def parse_raw_response(
    raw_data: dict,
    company: dict | None = None,
    file_path: Path | None = None,
) -> list[ExtractedCard]:
    path_label = str(file_path) if file_path else "<memory>"
    source_label = str(raw_data.get("source") or "unknown")
    status = raw_data.get("http_status")
    raw_content = raw_data.get("raw_content")

    if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status < 300:
        logger.warning(
            "Пропуск файла %s company_id=%s source=%s: HTTP %s",
            path_label,
            raw_data.get("company_id"),
            source_label,
            status,
        )
        return []

    if not raw_content:
        logger.warning(
            "Пропуск файла %s company_id=%s source=%s: пустой raw_content",
            path_label,
            raw_data.get("company_id"),
            source_label,
        )
        return []

    company_id = str(raw_data.get("company_id") or "").strip()
    source = str(raw_data.get("source") or "").strip()
    if not company_id or not source:
        logger.error(
            "Пропуск файла %s без company_id или source: company_id=%r source=%r",
            path_label,
            raw_data.get("company_id"),
            raw_data.get("source"),
        )
        return []
    scraped_at = parse_scraped_at(raw_data.get("fetched_at"))

    company = company or {}
    fallback_name = company.get("name", "")
    fallback_city = company.get("city", "")
    fallback_domain = company.get("website", "")

    request_url = str(raw_data.get("url") or "")
    is_twogis = source == "2gis" or request_url.startswith("2gis://")

    if is_twogis:
        try:
            payload = json.loads(raw_content)
        except (json.JSONDecodeError, TypeError) as err:
            logger.error(
                "Ошибка разбора файла %s source=%s company_id=%s: %s",
                path_label,
                source,
                company_id,
                err,
            )
            return []

        records = build_twogis_cards(
            payload,
            company_name=fallback_name,
            fallback_city=fallback_city,
            fallback_domain=fallback_domain,
            source=source or "2gis",
            max_cards=None,
        )
    else:
        page_url = str(raw_data.get("final_url") or request_url)
        records = [
            extract_from_html(
                html=raw_content,
                page_url=page_url,
                city=fallback_city,
                fallback_domain=fallback_domain,
                fallback_name=fallback_name,
                source=source or "official_website",
            )
        ]

    cards: list[ExtractedCard] = []
    for record in records:
        url = (record.get("URL") or "").strip()
        if not url:
            logger.warning(
                "Пропуск карточки в файле %s company_id=%s source=%s без прямого URL",
                path_label,
                company_id,
                source,
            )
            continue

        name = str(record.get("название") or fallback_name).strip()
        if not name:
            logger.warning(
                "Пропуск карточки в файле %s source=%s company_id=%s без названия",
                path_label,
                source,
                company_id,
            )
            continue

        address = str(record.get("адрес точки") or "").strip()
        if not is_twogis and (not address or " | " in address):
            logger.warning(
                "Адрес в файле %s source=%s company_id=%s неоднозначен; "
                "сохраняю одну карточку страницы без разбиения на филиалы",
                path_label,
                source,
                company_id,
            )

        cards.append(
            ExtractedCard(
                company_id=company_id,
                source=str(record.get("источник") or source).strip(),
                raw_file=str(file_path) if file_path else "",
                name=name,
                own_domain=resolve_own_domain(record.get("собственный домен"), fallback_domain),
                address=address,
                city=str(record.get("город") or "").strip(),
                schedule=str(record.get("график") or "").strip(),
                services=str(record.get("услуги") or "").strip(),
                url=url,
                scraped_at=scraped_at,
            )
        )

    return cards


def parse_raw_file(file_path: Path, companies: dict[str, dict]) -> list[ExtractedCard]:
    try:
        with open(file_path, "r", encoding="utf-8") as file:
            raw_data = json.load(file)
    except (OSError, json.JSONDecodeError) as err:
        logger.error(
            "Не удалось прочитать файл %s source=unknown: %s",
            file_path,
            err,
        )
        return []

    if not isinstance(raw_data, dict):
        logger.error(
            "Файл %s source=unknown не содержит JSON-объект",
            file_path,
        )
        return []

    company_id = str(raw_data.get("company_id") or "").strip()
    company = companies.get(company_id)
    if company is None:
        logger.warning(
            "В файле %s source=%s company_id=%s не найден в companies.csv",
            file_path,
            raw_data.get("source", "unknown"),
            company_id,
        )

    try:
        cards = parse_raw_response(raw_data, company, file_path)
        if not cards:
            logger.warning(
                "В файле %s source=%s не найдено пригодных карточек",
                file_path,
                raw_data.get("source", "unknown"),
            )
        return cards
    except Exception:
        logger.exception(
            "Ошибка разбора файла %s (source=%s)",
            file_path,
            raw_data.get("source", "unknown"),
        )
        return []


CODE_GARBAGE_PATTERN = re.compile(
    r"(?:window\.|function\s*\(|var\s+|const\s+|let\s+|@media\s|document\.|gtag\(|ym\()",
    flags=re.IGNORECASE,
)

UI_NOISE_PATTERN = re.compile(
    r"\bcookie\b|политик[аи]\s+конфиденциальност|персональн[ыхых]+\s+данн|"
    r"согласи[ея]\s+на\s+обработк|пользовательск[аое]\s+соглашени|публичн[аяое]\s+оферт|"
    r"\bинн\b|\bогрн\b|\bогрнип\b|\bкпп\b|оставьте\s+заявк|перезвоним|"
    r"личный\s+кабинет|войти|регистраци|корзин[аы]|ваканси[ия]|навигаци|"
    r"карта\s+сайт|все\s+права\s+защищен|абонемент|клубн[аяое]\s+карт|подпис[атьсяи]",
    flags=re.IGNORECASE,
)

REAL_ADDRESS_PATTERN = re.compile(
    r"(?:(?:г\.?|город)\s+[А-Яа-яЁё\-]+(?:[\s,-]+))?"
    r"(?:ул\.?|улица|пр-?кт|проспект|наб\.?|набережная|ш\.?|шоссе|пер\.?|переулок|"
    r"б-?р|бульвар|пл\.?|площадь|проезд|аллея)\s+[А-Яа-яЁёA-Za-z0-9\- ]{2,45}?[,.\s]+"
    r"(?:д\.?|дом|№)?\s*\d+[А-Яа-яЁё0-9/\-]*(?:\s*(?:корп\.?|к\.?|стр\.?|строение|лит\.?)\s*[А-Яа-яЁё0-9\-]+)?",
    flags=re.IGNORECASE,
)

SCHEDULE_HINT_PATTERN = re.compile(
    r"(?:пн|вт|ср|чт|пт|сб|вс|понедельник|вторник|среда|четверг|пятница|суббота|воскресенье|"
    r"ежедневно|круглосуточно|24/7|без\s+выходных|график\s+работы|режим\s+работы|"
    r"часы\s+работы|время\s+работы|работаем|\d{1,2}[:.]\d{2}\s*[-–—до]\s*\d{1,2}[:.]\d{2})[^.\n;|]{0,80}",
    flags=re.IGNORECASE,
)


def _clean_text(value: str) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip(" \t\r\n·•|—–-,;")


def _is_noisy(text: str) -> bool:
    if not text or CODE_GARBAGE_PATTERN.search(text) or UI_NOISE_PATTERN.search(text):
        return True
    return False


def _add_unique(
    items: list[str],
    candidate: str,
    max_items: int = 20,
    max_len: int = 180,
    check_noise: bool = True,
) -> None:
    cleaned = _clean_text(candidate)
    if not cleaned or len(cleaned) > max_len:
        return
    if check_noise and _is_noisy(cleaned):
        return
    if len(items) < max_items and cleaned not in items:
        items.append(cleaned)


def _extract_domain(page_url: str) -> str:
    if not page_url:
        return ""
    target = page_url if "://" in page_url else f"https://{page_url}"
    host = urlparse(target).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def _parse_json_ld(soup: BeautifulSoup) -> dict:
    found = {
        "names": [],
        "addresses": [],
        "cities": [],
        "hours": [],
        "services": [],
    }

    for tag in soup.find_all("script", type="application/ld+json"):
        raw = tag.string or tag.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue

        stack = list(data if isinstance(data, list) else [data])
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
                continue
            if not isinstance(node, dict):
                continue

            for key in ("@graph", "department", "subOrganization", "location"):
                val = node.get(key)
                if isinstance(val, list):
                    stack.extend(val)
                elif isinstance(val, dict):
                    stack.append(val)

            if isinstance(node.get("name"), str):
                _add_unique(found["names"], node["name"], max_items=5, max_len=140)

            addr = node.get("address")
            if isinstance(addr, dict):
                locality = _clean_text(addr.get("addressLocality", ""))
                street = _clean_text(addr.get("streetAddress", ""))
                region = _clean_text(addr.get("addressRegion", ""))
                _add_unique(found["cities"], locality, max_items=5, max_len=60)
                combined = ", ".join(p for p in [locality, street] if p) or region
                _add_unique(found["addresses"], combined, max_items=10, max_len=180)
            elif isinstance(addr, str):
                _add_unique(found["addresses"], addr, max_items=10, max_len=180)

            hours = node.get("openingHours") or node.get("openingHoursSpecification")
            if isinstance(hours, list):
                for item in hours:
                    if isinstance(item, str):
                        _add_unique(found["hours"], item, max_items=10, max_len=140)
                    elif isinstance(item, dict):
                        days = item.get("dayOfWeek", "")
                        if isinstance(days, list):
                            days = ", ".join(_clean_text(d) for d in days if d)
                        opens = _clean_text(item.get("opens", ""))
                        closes = _clean_text(item.get("closes", ""))
                        line = " ".join(x for x in [str(days), f"{opens}-{closes}".strip("-")] if x)
                        _add_unique(found["hours"], line, max_items=10, max_len=140)
            elif hours:
                _add_unique(found["hours"], str(hours), max_items=10, max_len=140)

            for catalog_key in ("hasOfferCatalog", "makesOffer"):
                cat = node.get(catalog_key)
                if isinstance(cat, dict) and isinstance(cat.get("itemListElement"), list):
                    for el in cat["itemListElement"]:
                        if isinstance(el, dict):
                            item_obj = el.get("itemOffered") or el.get("item") or el
                            if isinstance(item_obj, dict) and isinstance(item_obj.get("name"), str):
                                _add_unique(found["services"], item_obj["name"], max_items=25, max_len=100)

    return found


def _extract_name(soup: BeautifulSoup, ld_names: list[str], fallback_name: str) -> str:
    candidates = list(ld_names)

    for sel in [
        ("meta", {"property": "og:site_name"}),
        ("meta", {"property": "og:title"}),
        ("meta", {"name": "application-name"}),
    ]:
        tag = soup.find(sel[0], attrs=sel[1])
        if tag and tag.get("content"):
            _add_unique(candidates, tag["content"], max_items=6, max_len=140)

    if soup.title and soup.title.string:
        _add_unique(candidates, soup.title.string, max_items=6, max_len=140)

    h1 = soup.find("h1")
    if h1:
        _add_unique(candidates, h1.get_text(" ", strip=True), max_items=6, max_len=140)

    _add_unique(candidates, fallback_name, max_items=6, max_len=140, check_noise=False)
    return " | ".join(candidates[:3])


def _extract_city(soup: BeautifulSoup, ld_cities: list[str], fallback_city: str, page_text: str) -> str:
    candidates = []
    _add_unique(candidates, fallback_city, max_items=5, max_len=60, check_noise=False)
    for c in ld_cities:
        _add_unique(candidates, c, max_items=5, max_len=60)

    for el in soup.find_all(attrs={"itemprop": ["addressLocality", "addressRegion"]}):
        val = el.get("content") or el.get_text(" ", strip=True)
        _add_unique(candidates, val, max_items=5, max_len=60)

    for m in re.finditer(r"(?:г\.?|город)\s+([А-Яа-яЁё][А-Яа-яЁё\-]{1,25})", page_text, flags=re.IGNORECASE):
        _add_unique(candidates, m.group(1), max_items=5, max_len=60)

    return " | ".join(candidates[:3])


def _extract_address(soup: BeautifulSoup, ld_addresses: list[str], page_text: str) -> str:
    candidates = list(ld_addresses)

    for el in soup.find_all(attrs={"itemprop": ["streetAddress", "address"]}):
        val = el.get("content") or el.get_text(" ", strip=True)
        _add_unique(candidates, val, max_items=12, max_len=180)

    for tag in soup.select("address, [class*='address'], [class*='addr'], [class*='contact'], [class*='location'], footer"):
        txt = _clean_text(tag.get_text(" ", strip=True))
        if not txt or len(txt) > 2500 or CODE_GARBAGE_PATTERN.search(txt):
            continue
        for m in REAL_ADDRESS_PATTERN.finditer(txt):
            _add_unique(candidates, m.group(0), max_items=12, max_len=160)

    for m in REAL_ADDRESS_PATTERN.finditer(page_text):
        _add_unique(candidates, m.group(0), max_items=12, max_len=160)

    return " | ".join(candidates[:8])


def _extract_schedule(soup: BeautifulSoup, ld_hours: list[str], page_text: str) -> str:
    candidates = list(ld_hours)

    for el in soup.find_all(attrs={"itemprop": "openingHours"}):
        val = el.get("content") or el.get_text(" ", strip=True)
        _add_unique(candidates, val, max_items=10, max_len=140)

    for tag in soup.select("[class*='schedule'], [class*='hours'], [class*='worktime'], [class*='time'], [class*='contact'], footer"):
        txt = _clean_text(tag.get_text(" ", strip=True))
        if not txt or len(txt) > 2500 or CODE_GARBAGE_PATTERN.search(txt):
            continue
        for m in SCHEDULE_HINT_PATTERN.finditer(txt):
            _add_unique(candidates, m.group(0), max_items=10, max_len=120)

    for m in SCHEDULE_HINT_PATTERN.finditer(page_text):
        _add_unique(candidates, m.group(0), max_items=10, max_len=120)

    return " | ".join(candidates[:6])


def _extract_services(soup: BeautifulSoup, ld_services: list[str]) -> str:
    services = list(ld_services)
    skip_exact = {"главная", "меню", "контакты", "о нас", "цены", "расписание", "услуги", "подробнее"}

    for item in soup.select("li, [class*='service'], [class*='uslug'], [class*='card']"):
        if item.find_parent(["nav", "header", "footer"]):
            continue
        label = _clean_text(item.get_text(" ", strip=True))
        if 3 <= len(label) <= 90 and label.lower() not in skip_exact:
            _add_unique(services, label, max_items=25, max_len=90)
        if len(services) >= 25:
            break

    return " | ".join(services[:20])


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
            "название": _clean_text(fallback_name),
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

    canonical = soup.find("link", rel=lambda v: v and "canonical" in str(v).lower())
    if canonical and canonical.get("href"):
        canon_domain = _extract_domain(canonical["href"])
        if canon_domain and not domain:
            domain = canon_domain

    ld = _parse_json_ld(soup)
    page_text = _clean_text(soup.get_text(" ", strip=True))

    return {
        "название": _extract_name(soup, ld["names"], fallback_name),
        "собственный домен": domain,
        "адрес точки": _extract_address(soup, ld["addresses"], page_text),
        "город": _extract_city(soup, ld["cities"], city, page_text),
        "график": _extract_schedule(soup, ld["hours"], page_text),
        "услуги": _extract_services(soup, ld["services"]),
        "URL": page_url,
        "дата": collected_date,
        "источник": source,
    }
