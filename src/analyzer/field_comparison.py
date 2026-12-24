"""Сравнение полей в размеченных парах и в двух снимках одного источника."""
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from src.normalizer.domain import normalize_own_domain
from src.normalizer.fields import normalize_address, normalize_city, normalize_name

FIELDS = {"name": "Название", "address": "Адрес", "schedule": "График",
          "services": "Услуги", "city": "Город", "own_domain": "Домен"}
HEADERS = {"name": "название", "address": "адрес точки", "city": "город",
           "own_domain": "собственный домен", "schedule": "график", "services": "услуги",
           "url": "URL", "date": "дата", "source": "источник"}
STATUS = {"match": "Совпало", "different": "Различие", "left_missing": "Нет слева",
          "right_missing": "Нет справа", "both_missing": "Нет обоих"}
RULES = {
    "name": "Сохранить написание с подтверждённой страницы филиала и варианты из справочников. "
            "Разные бренды при одном адресе проверить вручную.",
    "address": "Сверять город, улицу, дом, корпус и литеру. При расхождении или нескольких адресах "
               "приостановить перенос до сверки конкретной точки.",
    "schedule": "Проверять дату действия, дни недели и назначение часов. Не смешивать режим клуба "
                "и отдела продаж. Приоритет у актуальной публикации филиала.",
    "services": "Сохранять общие услуги и происхождение каждой записи. Уникальные услуги сверить "
                "с перечнем филиала. Рубрика каталога не гарантирует услугу.",
    "city": "Проверить город по полному адресу. Не переносить город поиска автоматически. "
            "При разных городах заблокировать автослияние.",
    "own_domain": "Сверить домен с контактами филиала. Общий сайт сети или подстановка из поискового "
                  "запроса не подтверждают филиал.",
}
DAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
TIME = r"((?:[01]?\d|2[0-3]):[0-5]\d|24:00)"


def parts(text):
    return [s.strip() for s in text.split("|") if s.strip()]


def hours(text):
    """Только явные интервалы. Произвольные фрагменты HTML не превращаем в часы."""
    intervals = {}
    daily = False
    for part in re.split(r"[|;\n]", text):
        s = part.strip()
        if re.fullmatch(r"(?:24/7|круглосуточно|ежедневно 24/7)", s):
            daily = True
            continue
        found = re.fullmatch(r"(пн-пт|сб,\s*вс|ежедневно|" + "|".join(DAYS) +
                             r")\s*:?\s*" + TIME + r"\s*-\s*" + TIME, s)
        if not found:
            continue
        day, start, end = found.groups()
        days = (DAYS[:5] if day == "пн-пт" else DAYS[5:] if day.startswith("сб,")
                else DAYS if day == "ежедневно" else (day,))
        for key in days:
            period = start.zfill(5) + "-" + end.zfill(5)
            if key in intervals and intervals[key] != period:
                return ["противоречивые интервалы"]
            intervals[key] = period
    if daily and any(t != "00:00-24:00" for t in intervals.values()):
        return ["противоречивые интервалы"]
    if daily or (len(intervals) == 7 and set(intervals.values()) == {"00:00-24:00"}):
        return ["24/7"]
    if intervals:
        return [f"{d} {intervals[d]}" for d in DAYS if d in intervals]
    # Если часы указаны, но формат не распознан, сохраняем интервалы для проверки.
    spans = re.findall(TIME + r"\s*-\s*" + TIME, text)
    return list(dict.fromkeys(f"без привязки к дням {a.zfill(5)}-{b.zfill(5)}" for a,b in spans))


def normalize(field, raw):
    text = normalize_name(raw).replace("ё", "е")
    values = parts(text)
    if field == "schedule":
        return hours(text)
    if field == "name":
        values = [re.sub(r"[^\w]+", "", re.sub(r"^фитнес-клуб\s+", "", s.partition(",")[0]))
                  for s in values]
    elif field == "address":
        values = [normalize_address(re.sub(r"\bд\.\s*(?=\d)", "дом ", s),
                                    ["санкт-петербург"]) for s in values]
    elif field == "city":
        values = [normalize_city(s) for s in values]
    elif field == "own_domain":
        values = [normalize_own_domain(s) for s in values]
    elif field == "services":
        values = [s for s in values if not re.match(r"^\d[\d\s.,]*\s*(?:руб|₽)", s)]
    return sorted(set(filter(None, values)))


def compare(field, a, b):
    if not a or not b:
        return "both_missing" if not a and not b else "left_missing" if not a else "right_missing"
    if field == "name":
        return "match" if set(a) & set(b) else "different"
    return "match" if a == b else "different"


def recommendation(field, status, a, b, temporal):
    if temporal:
        return {"match": "Изменений в нормализованном поле не видно.",
                "different": "Проверить, изменились ли данные или способ извлечения. Сохранить обе версии.",
                "left_missing": "Значение появилось. Подтвердить по новой публикации.",
                "right_missing": "Значение пропало. Сохранить старое с датой и перепроверить.",
                "both_missing": "Оба среза без значения. Изменение оценить нельзя."}[status]
    if status == "both_missing":
        return "Запросить у филиала. Обе стороны без пригодного значения."
    if field == "own_domain":
        return "Проверить контакты. Домен мог быть подставлен из запроса."
    if field in ("city","address") and (len(a)>1 or len(b)>1):
        return "Проверить вручную. Встречаются несколько вариантов географии."
    if field == "schedule" and any("без привязки" in s or "противоречивые" in s for s in a+b):
        return "Сверить дни и часы вручную. Интервалы неоднозначны."
    if status == "match":
        return ("Сохранить оба написания. Есть общий вариант названия." if field == "name"
                else "Сохранить общее значение и ссылки на оба источника.")
    if status == "different":
        return RULES[field]
    side = "справа" if status == "left_missing" else "слева"
    return f"Значение есть {side}. Перенести только после проверки филиала и актуальности."


def parse_date(s):
    for fmt in ("%d.%m.%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return datetime.fromisoformat(s)


def later(first, second):
    a,b = parse_date(first), parse_date(second)
    if a.tzinfo and b.tzinfo:
        return b.astimezone(timezone.utc) > a.astimezone(timezone.utc)
    if a.tzinfo or b.tzinfo or len(first) <= 10 or len(second) <= 10:
        return b.date() > a.date()
    return b > a


def records(path):
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as file:
        data = json.load(file) if path.suffix.lower() == ".json" else list(csv.DictReader(file))
    if not isinstance(data,list):
        raise ValueError(f"{path}: нужен массив карточек или CSV")
    result = defaultdict(list)
    for row in data:
        raw = row.get("raw", row)
        card = {}
        for key, title in HEADERS.items():
            value = raw.get(key, raw.get(title, row.get(key)))
            if key == "date":
                value = value or raw.get("scraped_at") or row.get("scraped_at")
            if isinstance(value, list):
                value = " | ".join(map(str,value))
            card[key] = str(value or "").strip()
        url = urlsplit(card["url"])
        if url.scheme not in ("http","https") or not url.netloc or not card["source"]:
            raise ValueError(f"{path}: отсутствует источник или некорректный URL")
        if card not in result[card["url"]]:
            result[card["url"]].append(card)
    return result


def detail(left, right, reason, temporal=False):
    fields = {}
    for key in FIELDS:
        a,b = [normalize(key, c[key]) for c in (left,right)]
        status = compare(key,a,b)
        fields[key] = dict(left=a, right=b, status=status,
                           left_discarded=bool(left[key] and not a),
                           right_discarded=bool(right[key] and not b),
                           decision=recommendation(key,status,a,b,temporal))
    return dict(left=left,right=right,reason=reason,fields=fields)


def totals(cases):
    result = []
    for key in FIELDS:
        col = [c["fields"][key] for c in cases]
        freq = Counter(f["status"] for f in col)
        if sum(freq[k] for k in STATUS) != len(cases):
            raise ValueError("Нарушена сумма категорий")
        result.append(dict(field=key,total=len(col),comparable=freq["match"]+freq["different"],
                           **{k:freq[k] for k in STATUS},
                           rejected_left=sum(f["left_discarded"] for f in col),
                           rejected_right=sum(f["right_discarded"] for f in col)))
    return result


def analyze(cards, gold, repeat=None):
    """Слева и справа сохраняется порядок разметки. В динамике слева старый срез."""
    base = records(cards)
    with Path(gold).open(encoding="utf-8-sig",newline="") as file:
        reader = csv.DictReader(file)
        if not {"left_id","right_id","expected_label","reason"} <= set(reader.fieldnames or []):
            raise ValueError("Нужна ручная разметка в формате gold.csv")
        rows = list(reader)
    cases, used, seen = [], {}, set()
    for r in rows:
        a,b = r["left_id"].strip(), r["right_id"].strip()
        if not a or not b or a == b or frozenset((a,b)) in seen:
            raise ValueError(f"Повтор или неверная пара {a} / {b}")
        seen.add(frozenset((a,b)))
        if r["expected_label"] != "duplicate":
            continue
        if not r["reason"].strip():
            raise ValueError("Для подтверждённой пары нужно основание")
        for u in (a,b):
            if len(base[u]) != 1:
                raise ValueError(f"Для {u} нужно ровно одно исходное наблюдение, найдено {len(base[u])}")
            used[u] = base[u][0]
        if used[a]["source"] == used[b]["source"]:
            raise ValueError(f"Нужны разные источники для {a} и {b}")
        cases.append(detail(used[a],used[b],r["reason"]))
    if not cases:
        raise ValueError("Нет межисточниковых пар duplicate")
    groups = defaultdict(list)
    for c in cases:
        groups[c["left"]["source"],c["right"]["source"]].append(c)
    timeline, skipped = [], []
    if repeat:
        new = records(repeat)
        for url, card in used.items():
            candidates = [c for c in new[url] if c["source"] == card["source"]]
            why = ""
            if len(candidates) != 1:
                why = "нет повторной записи" if not candidates else "неоднозначный повтор"
            else:
                try:
                    if not later(card["date"],candidates[0]["date"]):
                        why = "нет более поздней даты"
                except ValueError:
                    why = "неизвестна дата"
            if why:
                skipped.append(dict(url=url, reason=why))
            else:
                timeline.append(detail(card,candidates[0],"Тот же источник и URL, более поздняя дата.",True))
    return dict(inputs=dict(cards=Path(cards).name, gold=Path(gold).name,
                            repeat=Path(repeat).name if repeat else None),
                pairs=cases, totals=totals(cases), sources=[
                    dict(left=a,right=b,totals=totals(group)) for (a,b),group in groups.items()],
                timeline=timeline, timeline_totals=totals(timeline), skipped=skipped,
                labels=FIELDS, statuses=STATUS, rules=RULES)
