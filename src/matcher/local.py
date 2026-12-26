"""Офлайн-сопоставление карточек клубов. Решения модели и эталон не участвуют в правилах."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .llm import Decision


def _compact(text):
    return re.sub(r"[^a-zа-я0-9]", "", (text or "").lower().replace("ё", "е"))


def _category(card):
    if card["source"] == "official_website":
        return "site"
    services = (card["raw"].get("services") or "").lower()
    primary = services.partition("|")[0]
    if re.search(r"центр красоты|spa-процедур|парикмахерск|услуги загара|массажист|косметолог", primary):
        if not re.search(r"фитнес|тренаж", card["norm"].get("name") or ""):
            return "related"
    if re.search(r"фитнес-клуб|тренаж[её]рн(?:ый|ые) зал", services):
        return "fitness"
    if re.search(
        r"кафе|столовые|ресторан|гостиниц|бизнес-центр|бухгалтер|юридическ|мфц|управления по|"
        r"школы|шиномонтаж|автомойки|агентства недвижимости|барбершоп|товары для творчества|"
        r"пряжа|спортивная одежда|мебельная фурнитура|культурно-досуговые|стоматологи", services
    ):
        return "other"
    if re.search(r"спортивное питание|кофейни|косметолог|эпиляция|маникюр|ногтевой", services):
        return "related"
    if re.search(r"спортивные секции|спортивные площадки|спортивных площадок", services):
        return "sport"
    return "unknown"


def _address(text, cross_catalog=False):
    if not text or "|" in text:
        return None
    if cross_catalog:
        text = re.sub(r"\bв о\b", "васильевского острова", text)
        text = re.sub(r"\b(линия) васильевского острова,", r"\1,", text)
    if "," not in text:
        text = re.sub(r" (\d+[а-я]{0,2}(?:[-/]\d+)?[а-я]{0,2})$", r", \1", text)
    match = re.fullmatch(
        r"((?:улица|проспект|переулок|площадь|шоссе|набережная|проезд|дорога|бульвар|линия|"
        r"большой проспект|малый проспект|\d+-я линия) [а-яё0-9 -]+), (\d+(?:[-/]\d+)*)([а-яё]?)(.*)", text
    )
    if not match:
        match = re.fullmatch(
            r"([а-яё -]+ (?:дорога|канал|аллея|линия|парк|проспект|площадь|улица|шоссе|"
            r"набережная|проезд|переулок|бульвар|проспект васильевского острова)), (\d+)([а-яё]?)(.*)", text
        )
    if not match:
        return None
    street, house, letter, extra = match.groups()
    if re.search(r"\b(до|подарков|свяжется|площадь клуба|телефон|сертификат|стоимость|оплата)\b", street):
        return None
    parts = dict(re.findall(r"(корпус|строение|литера) (\w+)", extra))
    if letter:
        parts["литера"] = letter
    return _compact(street), house, parts


def graph_cards(cards):
    """Граф должен сверять те же адреса, что и классификатор, без изменения входного снимка."""
    cross_catalog = any(c["source"] == "yandex_maps" for c in cards)
    for card in cards:
        address = _address(card["norm"].get("address"), cross_catalog)
        if not address:
            yield card
            continue
        street, house, parts = address
        extras = "".join(f" {name} {value}" for name, value in sorted(parts.items()))
        yield {**card, "norm": {**card["norm"], "address": f"{street}, {house}{extras}"}}


@dataclass
class _Profile:
    card: dict
    category: str
    brand: str
    title: str
    domain: str
    location: tuple | None
    terms: set
    variants: set

    @property
    def root(self):
        return ".".join(self.domain.split(".")[-2:])

    @property
    def base(self):
        return re.sub(r"(?:фитнес|fitness|club)$", "", self.brand)

    @property
    def source(self):
        return self.card["source"]


def _profile(card, cross_catalog):
    name = card["norm"].get("name") or ""
    title = name.partition(",")[0]
    brand = title
    if cross_catalog:
        brand = title.partition("|")[0].strip()
        brand = re.sub(r"\.\s*(?:ru|com|рф)$", "", brand)
        brand = re.sub(r"\s+(?:на|в)\s+.*", "", brand)
    else:
        brand = re.sub(r"\.ru$", "", brand)
    brand = _compact(brand)
    variants = {brand, *(_compact(v) for v in title.split("|"))}
    return _Profile(
        card, _category(card), brand, _compact(name), card["norm"].get("own_domain") or "",
        _address(card["norm"].get("address"), cross_catalog), set(re.findall(r"[а-яa-z]{3,}", title)),
        {v for v in variants if len(v) >= 3},
    )


def _on_site(club, site):
    domain = _compact(site.domain.split(".")[0])
    return any((len(v) >= 4 and v in site.title) or (len(v) >= 5 and v == domain)
               for v in club.variants)


def _prefix(a, b):
    return min(len(a.brand), len(b.brand)) >= 4 and (
        a.brand.startswith(b.brand) or b.brand.startswith(a.brand)
    )


class _Catalog:
    def __init__(self, cards):
        # When only 2GIS is available its domains may come from the search query.
        # With two catalogs we can also corroborate brand names using their websites.
        self.cross_catalog = any(c["source"] == "yandex_maps" for c in cards)
        self.profiles = {c["card_id"]: _profile(c, self.cross_catalog) for c in cards}
        self.sites = {p.domain: p for p in self.profiles.values() if p.category == "site" and p.domain}
        self.clubs = [p for p in self.profiles.values() if p.category == "fitness"]
        self.counts = Counter(p.brand for p in self.clubs)
        self.domains = defaultdict(set)
        self.by_domain = defaultdict(list)
        self.addresses = defaultdict(list)
        for club in self.clubs:
            self.addresses[club.brand].append(_compact(club.card["norm"].get("address")))
            if club.domain:
                self.domains[club.brand].add(club.root)
                self.by_domain[club.domain].append(club)
            if self.cross_catalog:
                for site in self.sites.values():
                    if _on_site(club, site):
                        self.domains[club.brand].add(site.root)

    def same_brand(self, a, b, different):
        if not self.cross_catalog:
            return a.brand == b.brand and bool(a.brand)
        if a.variants & b.variants or (len(a.base) >= 4 and a.base == b.base):
            return True
        if not _prefix(a, b):
            return False
        if self.domains[a.brand] & self.domains[b.brand] or (a.root and a.root == b.root):
            return True
        if not different:
            return False
        short, long = sorted((a, b), key=lambda p: len(p.brand))
        words = long.card["norm"]["name"].partition(",")[0].split()
        if len(words) < 2 or _compact(" ".join(words[:-1])) != short.brand:
            return False
        if self.counts[short.brand] < 3 or not self.domains[short.brand] or self.domains[long.brand]:
            return False
        suffix = _compact(words[-1])
        return bool(suffix) and any(suffix in address for address in self.addresses[long.brand] + self.addresses[short.brand])

    def distinct_brands(self, a, b):
        if not self.cross_catalog or min(len(a.brand), len(b.brand)) < 4:
            return False
        if a.brand in b.brand or b.brand in a.brand or self.domains[a.brand] & self.domains[b.brand]:
            return False
        generic = {"fitness", "фитнес", "club", "клуб", "stretch", "спорт", "sport", "house", "fit", "studio"}
        if (a.terms & b.terms) - generic:
            return False
        return all(self.counts[p.brand] >= 2 or self.domains[p.brand] or
                   (len(p.brand) >= 8 and len(p.card["norm"]["name"].partition(",")[0].split()) >= 2
                    and p.terms & {"stretch", "стретч", "house"})
                   for p in (a, b))

    def site_decision(self, club, site, same_address, different, conflict):
        name = club.brand
        same_domain = bool(club.domain and club.domain == site.domain)
        if club.category == "site":
            if club.domain and site.domain and not same_domain and club.brand and site.brand and not same_address:
                return "different_company", "Разные официальные сайты и названия, совпадений по адресу нет."
            return "uncertain", "Для связи двух сайтов недостаточно подтверждений."
        if club.category == "fitness" and self.cross_catalog and (not club.domain or same_domain):
            if same_address and not conflict and (_on_site(club, site) or (
                len(club.base) >= 5 and club.base in _compact(site.domain) and club.base in site.title
            )):
                return "same_branch", "Название клуба совпадает с брендом на сайте. Улица и номер дома совпадают, противоречий по корпусу и литере нет."
            if different and _on_site(club, site):
                return "different_branch", "Бренд клуба указан на сайте, но адреса двух точек различаются."
        if club.category == "fitness" and same_domain:
            if same_address:
                if conflict:
                    return "uncertain", "Совпадают улица и дом, но расходятся уточнения адреса."
                if name and (name in site.title or name in _compact(site.domain) or
                             (len(name) >= 5 and _compact(site.domain.split(".")[0]) in name)):
                    return "same_branch", "У сайта и карточки клуба совпадают бренд, домен, улица и дом. Указанные уточнения адреса совместимы."
            if different and len(name) >= 4 and name in site.title:
                return "different_branch", "Название клуба и сайт совпадают, но у каждой карточки указан свой адрес."
            if club.location and name and name not in site.title:
                anchors = [p for p in self.by_domain[site.domain] if p.brand and p.brand in site.title]
                if different:
                    anchor = next((p for p in anchors if p.location and p.location[:2] == site.location[:2]), None)
                    if anchor and not (name.startswith(anchor.brand) or anchor.brand.startswith(name)):
                        return "different_company", "Сайт по названию и адресу соответствует другому клубу в каталоге. Для этой карточки название и адрес расходятся."
                    if any(name.startswith(p.brand) and len(p.brand) >= 5 for p in anchors):
                        return "different_branch", "В названии есть бренд сайта и уточнение филиала. Адреса клубов различаются."
                if not site.location and anchors and all(not (name.startswith(p.brand) or p.brand.startswith(name)) for p in anchors):
                    if min(len(p.brand) for p in anchors) >= 4 and len(name) >= 4 and any(
                        other.domain != site.domain and name in other.title for other in self.sites.values()
                    ):
                        return "different_company", "Название клуба подтверждается другим официальным сайтом. На этом сайте указан другой бренд."
                    return "uncertain", "Домен совпадает, но название клуба отличается от названия на сайте. Нужна проверка источника домена."
        if club.category == "other" and club.location and not same_address and (
            site.location or re.search(r"фитнес|fitness|спорт|sport|трениров", site.title)
        ):
            return "different_company", "Категория услуг в каталоге отличается от профиля сайта. Совпадение домена из поиска не доказывает связь."
        if club.domain and site.domain and not same_domain and name and name not in site.title and not same_address:
            if not self.cross_catalog or not _on_site(club, site):
                return "different_company", "У сайта и карточки разные домены и названия. Связь брендов по адресу не подтверждается."
        if "multiple_addresses" in site.card.get("flags", []):
            return "uncertain", "Сайт перечисляет несколько адресов. Неясно, относится ли вся страница к одному филиалу."
        if not site.location:
            return "uncertain", "У сайта нет однозначного адреса филиала."
        if not club.location:
            return "uncertain", "У карточки каталога нет однозначного адреса."
        return "uncertain", "По сайту и карточке каталога нельзя однозначно установить связь между точками."

    def fitness_decision(self, a, b, same_address, different, conflict):
        same_name = bool(a.brand and a.brand == b.brand)
        same_domain = bool(a.domain and a.domain == b.domain)
        shared = self.same_brand(a, b, different)
        if same_address:
            if conflict and shared and self.cross_catalog:
                return "uncertain", "Указаны разные корпуса, строения или литеры одного дома. Требуется проверка адреса."
            if conflict and not same_name and a.domain and b.domain and not same_domain:
                return "different_company", "У клубов разные названия и домены. В одном здании указаны разные литеры или корпуса."
            if not conflict and shared and self.cross_catalog and (a.source != b.source or same_domain):
                return "same_branch", "Совпадают бренд, профиль услуг, улица и номер дома. Уточнения адресов не противоречат друг другу."
            if not self.cross_catalog and same_name and same_domain and a.location[2] == b.location[2]:
                return "same_branch", "Совпадают название, профиль услуг, домен и полный адрес."
            return None
        if not different:
            return None
        if same_name:
            if self.cross_catalog and a.source == b.source == "2gis" and self.counts[a.brand] == 2 and not self.domains[a.brand]:
                if a.card["norm"]["name"].partition(",")[2] != b.card["norm"]["name"].partition(",")[2]:
                    return "uncertain", "Совпадает только короткое название. Категории и адреса различаются, общего сайта нет."
            reason = "Совпадают название клуба и профиль услуг. Указаны разные адреса."
            if a.domain and b.domain and not same_domain:
                reason += " Домены расходятся, поэтому связь требует проверки."
            return "different_branch", reason
        if shared:
            if a.domain and b.domain and a.root != b.root and not self.domains[a.brand] & self.domains[b.brand]:
                return "uncertain", "Названия похожи, но указаны разные домены и адреса. Принадлежность к одной сети не подтверждена."
            return "different_branch", "Названия относятся к одному бренду с разными вариантами написания. Указаны разные адреса и фитнес-услуги."
        if same_domain and _prefix(a,b):
            return "different_branch", "У клубов совпадает основа названия, домен и профиль услуг. Адреса разные."
        if same_domain and min(len(a.brand), len(b.brand)) >= 4 and not _prefix(a,b):
            site = self.sites.get(a.domain)
            if site and (a.brand in site.title) != (b.brand in site.title):
                if not (a.terms & b.terms) - {"фитнес", "fitness", "club", "спорт", "sport", "fit"}:
                    return "different_company", "Домен совпал, но на сайте указан только один из двух брендов. Названия и адреса клубов различаются."
        if a.domain and b.domain and not same_domain and not _prefix(a,b):
            return "different_company", "У клубов разные названия, домены и адреса."
        if self.cross_catalog and min(len(a.brand),len(b.brand)) >= 4:
            left, right = self.domains[a.brand], self.domains[b.brand]
            if left and right and not left & right:
                if _prefix(a,b):
                    return "uncertain", "У похожих названий разные собственные домены. Нужна проверка связи сетей."
                return "different_company", "У брендов независимые сайты и разные адреса, названия не совпадают."
        if self.distinct_brands(a,b):
            return "different_company", "В каталоге отдельно подтверждаются два разных бренда. Названия и адреса различаются, общего домена нет."
        return None

    def decide(self, a, b):
        if a.category == "site":
            a,b = b,a
        known = bool(a.location and b.location)
        same_address = known and a.location[:2] == b.location[:2]
        different = known and not same_address
        conflict = same_address and any(
            a.location[2][key] != b.location[2][key] for key in a.location[2].keys() & b.location[2].keys()
        )
        categories = {a.category, b.category}
        if b.category == "site":
            return self.site_decision(a,b,same_address,different,conflict)
        if categories == {"fitness"}:
            result = self.fitness_decision(a,b,same_address,different,conflict)
            if result:
                return result
        if conflict and a.brand != b.brand and len(categories) == 2 and "unknown" not in categories:
            return "different_company", "У организаций разные названия и виды деятельности, а помещения или корпуса различаются."
        if different and categories == {"other"}:
            services = [p.card["raw"]["services"].split(" | ") for p in (a,b)]
            if not set(services[0]) & set(services[1]):
                return "different_company", "Разные адреса и непересекающиеся категории услуг указывают на разные организации."
            if a.brand == b.brand and services[0][0] == services[1][0] != "МФЦ":
                return "different_branch", "У двух точек совпадают название и основная категория услуг, а адреса различаются."
        if different and len(categories) == 2 and "other" in categories and "unknown" not in categories:
            return "different_company", "Адреса и виды деятельности различаются. Общий домен в карточках поиска не доказывает связь."
        if different and categories == {"fitness", "related"} and not (a.brand.startswith(b.brand) or b.brand.startswith(a.brand)):
            return "different_company", "В карточках различаются названия, адреса и направления деятельности."
        if not known:
            return "uncertain", "Не хватает корректного адреса одной из карточек."
        if same_address:
            return "uncertain", "Совпадает адрес, но недостаточно данных о связи организаций в одном здании."
        if len(categories) > 1:
            return "uncertain", "Адреса и профили услуг различаются. Нельзя установить, связаны ли организации."
        return "uncertain", "Разных адресов недостаточно для вывода о принадлежности к одной сети."


def classify_local(cards, pairs):
    catalog = _Catalog(cards)
    for pair in pairs:
        left, right = pair["left_id"], pair["right_id"]
        label, reason = catalog.decide(catalog.profiles[left], catalog.profiles[right])
        yield Decision(left_id=left, right_id=right, label=label, reason=reason)
