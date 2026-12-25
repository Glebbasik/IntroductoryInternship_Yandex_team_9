import re
from urllib.parse import urlsplit

CATALOG_DOMAINS = frozenset(
    {
        "2gis.ru",
        "2gis.com",
        "yandex.ru",
        "yandex.com",
        "yandex.kz",
        "yandex.by",
        "yandex.net",
        "яндекс.рф",
        "2gis.kz",
        "2gis.by",
        "2gis.kg",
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


def is_catalog_domain(domain: str | None) -> bool:
    if not domain:
        return False
    host = domain.lower()
    return any(host == cat or host.endswith(f".{cat}") for cat in CATALOG_DOMAINS)


def normalize_own_domain(value: str) -> str | None:
    """Принимает только поле сайта компании. URL источника сюда не передаётся."""
    if not value.startswith("//") and "://" not in value:
        value = "//" + value
    try:
        url = urlsplit(value)
        if url.scheme not in ("", "http", "https") or url.username is not None:
            return None
        host = (url.hostname or "").rstrip(".").removeprefix("www.")
        # Кириллическое имя и его Punycode встречаются в разных источниках.
        host = host.encode("idna").decode("idna").lower()
    except ValueError:
        return None

    labels = host.split(".")
    if len(labels) < 2 or labels[-1].isdigit() or is_catalog_domain(host):
        return None
    if any(not re.fullmatch(r"[^\W_]+(?:-+[^\W_]+)*", part) for part in labels):
        return None
    return host
