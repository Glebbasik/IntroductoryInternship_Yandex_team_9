import re

_PUNCTUATION = str.maketrans({
    **dict.fromkeys("«»“”„‟", '"'),
    **dict.fromkeys("‘’`", "'"),
    **dict.fromkeys("‐‑‒–—−", "-"),
})


def _clean(value: str) -> str:
    text = " ".join(value.lower().translate(_PUNCTUATION).split())
    return re.sub(r"\s*-\s*", "-", text)


def normalize_name(value: str) -> str:
    # Категория после запятой и уточнение филиала остаются частью названия.
    return re.sub(r"\s*,\s*", ", ", _clean(value)).strip(" ,")


def normalize_city(value: str) -> str:
    city = re.sub(r"^(?:город\b|г\.|г\s)\s*", "", _clean(value)).strip(" .,")
    if city in {"спб", "с-пб", "с.-петербург", "санкт петербург", "санкт-петербург"}:
        return "санкт-петербург"
    if city == "мск":
        return "москва"
    return city


_STREET_TYPES = {
    "ул": "улица", "пр": "проспект", "пр-т": "проспект", "пр-кт": "проспект", "просп": "проспект",
    "пер": "переулок", "наб": "набережная", "ш": "шоссе", "пл": "площадь",
    "б-р": "бульвар", "бул": "бульвар", "пр-д": "проезд",
}
_STREET_WORDS = set(_STREET_TYPES.values())
_HOUSE = re.compile(r"(?<!\S)(?:дом\s*|д\s*)?(\d+(?:[-/]\d+)*[а-яёa-z]?)(?=\s|$)")
_PARTS = (
    (r"(?:корпус|корп|к)\s*(?=\d)", "корпус"),
    (r"(?:строение|стр|ст|(?<=\d)с)\s*(?=\d)", "строение"),
    (r"(?:литера|литер|лит)\s*(?=[а-яёa-z]\b)", "литера"),
)


def normalize_address(value: str, cities: list[str]) -> str:
    text = _clean(value)
    prefix, comma, rest = text.partition(",")
    city = normalize_city(prefix)
    if comma and rest.strip() and city in cities:
        address = _street_and_house(rest)
        # При нескольких городах одинаковые улицы могут относиться к разным точкам.
        return address if len(cities) == 1 else f"{city}, {address}"
    return _street_and_house(text)


def _street_and_house(text: str) -> str:
    text = re.sub(r"[.,;№\s]+", " ", text).strip()
    text = re.sub(r"\s*/\s*", "/", text)
    # Разделяем и слитные формы «17к2», «17к2стр1», «11литА».
    for pattern, label in _PARTS:
        text = re.sub(rf"(?<![а-яёa-z]){pattern}", f" {label} ", text)
    text = " ".join(text.split())
    # Число может быть частью названия («улица 8 Марта», «1-я Советская»).
    main = re.split(
        r"\s(?:корпус|строение|литера|офис|оф|помещение|пом|этаж|кв|квартира|\+7)\s",
        text,
        maxsplit=1,
    )[0]
    numbers = list(_HOUSE.finditer(main))
    house = numbers[-1] if numbers else None
    street = text[:house.start()].strip() if house else text
    words = [_STREET_TYPES.get(word, word) for word in street.split()]
    # В 2ГИС тип улицы часто идёт после названия («Цветочная улица»).
    if words and words[-1] in _STREET_WORDS and words[0] not in _STREET_WORDS:
        words.insert(0, words.pop())
    street = re.sub(r"\b(\d+)я\b", r"\1-я", " ".join(words))
    if not house:
        return street
    number = house.group(1) + text[house.end():]
    return f"{street}, {number}" if street else number
