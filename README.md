# Кейс 4: Сопоставление филиалов компаний

Учебный проект для сбора и сопоставления карточек компаний, поиска дублей и различения филиалов. Предусмотрены отдельные модули для сбора и нормализации данных, сопоставления карточек, анализа связей и визуализации результатов.

## Быстрая проверка без внешних сервисов

Нужны Python 3.15 и Poetry. Из корня проекта выполните

```bash
poetry install
poetry run python -m pytest -q
poetry run python -m scripts.run_matching --decisions data/processed/decisions.jsonl
```

В архиве есть полный набор из 296 решений. Для этого запуска не нужны `.env`, Docker, ключ 2ГИС и Ollama. Результат можно открыть в [отчёте](src/dashboard/report.md). Файл `output/candidates/predictions.jsonl` в архиве содержит 156 ответов отдельного незавершённого запуска с числовыми ID. Для него сохранён кэш, чтобы продолжить обработку командой `poetry run python -m scripts.run_candidates --classify all` после настройки модели.

## Проверка задачи № 14 без сервиса модели

[Результаты на реальных карточках и замер времени](examples/llm_run/README.md) входят в проект. Для демонстрации графа установите зависимости командой `poetry install` и выполните из корня проекта

```bash
poetry run python -m scripts.run_graph --predictions examples/llm_run/sample_predictions.jsonl --output output/sample_graph
```

В демонстрации используются только три решения. Файл `examples/decisions_fixture.jsonl` содержит отдельно подготовленные тестовые примеры всех четырёх меток. Для проверки работы модели перейдите к [настройке Ollama](#локальная-модель-ollama).

## Как запустить

Из корня проекта установите зависимости:

```bash
poetry install
```

Создайте локальный файл конфигурации:

```bash
cp .env.example .env
```

При необходимости измените значения в `.env`. В `TWOGIS_API_KEY` можно указать ключ API 2ГИС для сбора данных из каталога. Файл `.env` содержит локальные настройки и не должен попадать в Git.

Запустите PostgreSQL через Docker Compose:

```bash
docker compose up -d postgres
```

Убедитесь, что контейнер перешёл в состояние `healthy`:

```bash
docker compose ps
```

После запуска базы создайте таблицу `company_cards`:

```bash
poetry run python -m scripts.init_db
```

Скрипт использует SQLAlchemy-модель из `src/db/models.py`. При повторном запуске он создаёт отсутствующие таблицы и мигрирует существующую `company_cards`: добавляет отдельный `id` карточки, сохраняет `company_id` как идентификатор организации и устанавливает ограничение для повторной загрузки карточек. Имеющиеся строки сохраняются, в том числе уже существующие дубли одной исходной карточки.

### Локальная модель Ollama

Для проверки на готовой выгрузке достаточно Python с зависимостями проекта, файла `.env` и сервиса модели. Если `.env` уже есть, добавьте недостающие параметры из `.env.example`. Значение `LLM_TIMEOUT` задаётся в секундах.

```dotenv
LLM_BASE_URL=http://127.0.0.1:11434/v1
LLM_MODEL=qwen3:4b
LLM_TIMEOUT=180
```

Запустите из корня проекта. При первой загрузке `ollama-init` скачает модель в том `ollama-data`.

```bash
docker compose up -d ollama ollama-init
docker compose wait ollama-init
poetry run python -m scripts.check_llm
```

Проверка запрашивает список моделей и отправляет реальную пару StarFitness. Если сервис недоступен или модели нет в списке, скрипт укажет причину. Для проверки HTTP вручную с настройками по умолчанию можно отправить сокращённый пример.

```bash
curl -fsS --max-time 180 http://127.0.0.1:11434/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen3:4b","stream":false,"temperature":0,"reasoning_effort":"none","response_format":{"type":"json_object"},"messages":[{"role":"system","content":"Сравни точки и верни JSON с label (same_branch, different_branch, different_company, uncertain) и кратким reason на русском."},{"role":"user","content":"StarFitness, СПб, проспект Ветеранов 167 к. 1 и Star-Fitness, Санкт-Петербург, проспект Ветеранов, 167 корпус 1"}]}'
```

Текст ответа находится в `choices[0].message.content`. Полный запрос со схемой JSON формирует `src/matcher/model.py`.

### Классификация и граф

Для [классификации пар из CSV](src/matcher/README.md) выполните команды по порядку. Пробные запуски можно пропустить. Они создают отдельные файлы и сохраняют успешные решения для общего прогона.

```bash
poetry run python -m scripts.run_candidates --classify sample
poetry run python -m scripts.run_candidates --classify benchmark
poetry run python -m scripts.run_candidates --classify all
poetry run python -m scripts.run_graph
poetry run python -m scripts.run_matcher_evaluation --predictions output/candidates/predictions.jsonl --components output/graph/components.json
```

В `output/candidates/` появятся ответы на три контрольные пары, замер первых десяти пар с прогнозом в `benchmark.json` и полный файл `predictions.jsonl`. В `output/graph/` сохраняются [компоненты и спорные связи](src/graph/README.md). Для повторной сборки графа достаточно команды `poetry run python -m scripts.run_graph` и тех же исходных карточек. Отчёт о расхождениях с разметкой находится в `output/analyzer/matcher_report.json`.

Без `--classify` отбор работает офлайн. Для [карточек из БД или исходных JSON](docs/prepare_cards.md) добавляйте `--cards output/prepared/cards.json` ко всем командам отбора, графа и оценки в одном запуске. Файлы разных запусков могут содержать разные идентификаторы.

### Извлечение карточек из `data/raw/` в базу

Сначала скачайте исходные ответы и сохраните их в `data/raw/`:

```bash
poetry run python -m scripts.run_fetch
```

Этот шаг только сохраняет ответы в JSON-обёртки внутри `data/raw/`: у сайта в `raw_content` находится HTML, у 2ГИС — исходный текст JSON-ответа и разобранный JSON в `json_data`. Сборщик не извлекает карточки и не записывает результаты в CSV. Для сбора сайтов ключ 2ГИС не нужен. Успешные raw-файлы переиспользуются при следующих запусках; сборщик не использует старый `data/extracted_websites.csv`. Затем запустите офлайн-парсер:

```bash
poetry run python -m scripts.run_extract
```

Скрипт читает локальные JSON-обёртки из `data/raw/`, извлекает поля карточек (сайты и каталог 2ГИС) и записывает их в таблицу `company_cards` без запросов в сеть. В `own_domain` сохраняется собственный домен компании, не домен каталога. Карточки каталога и страницы сайта — самостоятельные записи. Если HTML-страница содержит несколько несвязанных адресов, сохраняется одна запись с полной строкой адресов: она не разбивается на вымышленные филиалы. Вставка идёт пакетами через `ON CONFLICT DO NOTHING` по стабильному ключу организации, источника и URL карточки. Логи пишутся в консоль и `logs/run_extract.log`.

### Нормализация карточек перед сопоставлением

Функция `normalize_card` принимает словарь с полями карточки (`название`, `собственный домен`, `город`, `адрес точки`).

```python
from src.normalizer import normalize_card

card = normalize_card({
    "name": "FitGround, фитнес-клуб",
    "own_domain": "https://www.FitGround.ru/contacts/",
    "city": "СПб",
    "address": "ул. Седова 11 | ул. Седова, д. 11",
})

assert card is not None
assert card["norm"]["city"] == "санкт-петербург"
assert card["norm"]["address"] == "улица седова, 11"
assert card["norm"]["own_domain"] == "fitground.ru"
assert card["flags"] == []
```

В выборку для сопоставления попадают только карточки Санкт-Петербурга. Если в непустом поле города нет варианта СПб или все адреса явно относятся к другим городам, `normalize_card` возвращает `None`. У страницы сети с несколькими адресами иногородние варианты исключаются из `norm.address`. При пустом поле города нормализатор сохраняет `norm.city = None`, а загрузчик пропускает такую запись. Исходные данные не изменяются.

Для `src/matcher/` формат результата описан типом `src.normalizer.NormalizedCard`. В `raw` хранятся четыре исходных поля, в `norm` — те же ключи с нормализованными строками или `None`. Идентификатор карточки, URL и остальные поля остаются в исходном словаре. Собственный домен берётся только из `own_domain`. Домены известных каталогов и их поддомены отбрасываются.

Варианты в каждом поле разделяются по `|`. После нормализации повторяющиеся значения удаляются, остальные соединяются через `|` в исходном порядке. Список `flags` содержит `missing_address` при отсутствии адреса или `multiple_addresses`, если осталось несколько адресов. При одном адресе список пуст. Нормализация сохраняет категории организаций, номера домов, корпуса, строения и литеры. Она не проверяет существование адреса и не определяет, относятся ли две карточки к одному филиалу.

Проверка правил и повторной обработки всей выгрузки

```bash
poetry run pytest tests/test_normalizer.py
```

### Тесты

```bash
poetry run pytest
```

### Просмотр карточек в базе

Количество карточек:

```bash
poetry run python -m scripts.show_cards --count
```

Все карточки со всеми полями:

```bash
poetry run python -m scripts.show_cards
```

Первые 10 карточек:

```bash
poetry run python -m scripts.show_cards --limit 10
```

Остановить контейнер, сохранив данные, можно командой:

```bash
docker compose down
```

Данные PostgreSQL хранятся в локальном каталоге `pgdata/`, который не отслеживается Git.

## Настройки PostgreSQL

В `.env.example` приведены значения для локального запуска:

| Переменная          | Назначение                   | Значение по умолчанию                                                       |
| ------------------- | ---------------------------- | --------------------------------------------------------------------------- |
| `POSTGRES_USER`     | Пользователь PostgreSQL      | `app_user`                                                                  |
| `POSTGRES_PASSWORD` | Пароль пользователя          | `change-me-locally`                                                         |
| `POSTGRES_DB`       | Имя базы данных              | `companies`                                                                 |
| `DATABASE_URL`      | URL подключения SQLAlchemy   | `postgresql+psycopg2://app_user:change-me-locally@localhost:5430/companies` |
| `TWOGIS_API_KEY`    | Необязательный ключ API 2ГИС | пусто — сбор 2ГИС пропускается                                              |

Замените пароль в `POSTGRES_PASSWORD` и `DATABASE_URL` на свой. Docker Compose публикует PostgreSQL только на `127.0.0.1:5430` хоста.

Модуль `src/db/session.py` загружает переменные из `.env`, создаёт SQLAlchemy `engine` и фабрику сессий `SessionLocal`. Для подключения к базе переменная `DATABASE_URL` обязательна.

## Модель данных

ORM-модель `CompanyCards` описывает таблицу `company_cards` со следующими полями:

- `id` — первичный ключ (autoincrement);
- `company_id` — строковый идентификатор компании из `data/companies.csv` (индексируется, у одной компании может быть несколько карточек-филиалов);
- `card_key` — стабильный ключ повтора карточки для пары организация/источник;
- `raw_file` — путь к исходному raw-файлу;
- `name`, `own_domain`, `address`, `city`, `schedule`, `services`, `url`, `scraped_at` — данные карточки компании;
- `source` — источник карточки.

У карточки есть отдельный первичный ключ `id`. Ограничение `uq_company_cards_company_source_card_key` предотвращает повторную загрузку одной карточки для того же источника и организации. `raw_file` хранит путь к файлу-источнику. Запустите `scripts.init_db` для применения миграции существующей таблицы; существующие строки сохраняются, а уже имеющиеся повторные строки получают отдельные legacy-ключи.

## Структура проекта

```text
├── data/                 # Исходные и обработанные данные (сырые ответы — в data/raw/)
├── logs/                 # Логи запусков (сами *.log не отслеживаются Git)
├── scripts/
│   ├── init_db.py        # Создание таблиц по ORM-моделям
│   ├── run_fetch.py      # Сбор сырых ответов сайтов и 2ГИС в data/raw/
│   ├── run_extract.py    # Офлайн-парсинг data/raw/ и загрузка карточек в PostgreSQL
│   └── show_cards.py     # Просмотр количества карточек и содержимого таблицы
├── src/
│   ├── analyzer/         # Анализ данных
│   ├── collector/        # Сбор данных и парсер 2ГИС
│   ├── dashboard/        # Визуализация
│   ├── db/               # Подключение к БД и ORM-модели
│   ├── extractor/        # Разбор HTML и локальных raw-файлов
│   ├── graph/            # Работа с графами
│   ├── matcher/          # Сопоставление карточек
│   └── normalizer/       # normalize_card — нормализация полей и флаги качества
├── tests/                # Тесты
├── .env.example          # Шаблон локальных настроек
├── docker-compose.yml    # PostgreSQL и локальная модель Ollama
├── poetry.lock           # Зафиксированные версии зависимостей
└── pyproject.toml        # Настройки Poetry и проекта
```

## Данные

Текущий сборщик `scripts/run_fetch.py` получает данные с официальных сайтов компаний и из API 2ГИС. Для 2ГИС нужен `TWOGIS_API_KEY`; без него сборщик всё равно сохраняет ответы сайтов. Источники Яндекс Карт и Zoon упоминаются в исходных данных проекта, но отдельные сборщики для них сейчас не реализованы.

Сборщик сохраняет исходные ответы в `data/raw/`, а `scripts/run_extract.py` отдельно разбирает эти файлы и загружает карточки в БД. CSV `data/extracted_websites.csv` — старый результат предыдущего процесса; скрипты сбора и извлечения его не создают и не используют. Единый демонстрационный пайплайн сопоставления использует этот CSV как входной набор.

## Единый запуск сопоставления

Для запуска полного пайплайна с локальной моделью Ollama из корня проекта:

```bash
poetry run python -m scripts.run_matching --live
```

Для повторной демонстрации по сохранённым решениям без обращения к модели:

```bash
poetry run python -m scripts.run_matching --decisions data/processed/decisions.jsonl
```

При запуске `--live` полный файл решений заменяется только после успешной классификации всех пар. При сбоях отдельных запросов ответы остаются в `data/processed/decisions.partial.jsonl`. Для повторного показа используйте решения от того же набора карточек.

Входные данные:

- `data/extracted_websites.csv` — исходные карточки;
- `tests/fixtures/gold.csv` — эталонная разметка (при наличии).

Обработанные данные сохраняются в `data/processed/`. Итоговый Markdown-отчёт находится в `src/dashboard/report.md`.

Подробное описание режимов и выходных файлов: [docs/matching_pipeline.md](docs/matching_pipeline.md).

Сквозные тесты:

```bash
poetry run pytest tests/test_matching_pipeline.py
```

Повторный запуск по сохранённым ответам обрабатывает 146 карточек и 296 пар. Граф строит 134 компоненты. Две пары с одинаковыми номерами домов на разных улицах попадают на проверку с причиной `address_conflict`. На эталонной выборке классификатор верно определил 10 из 12 однозначно размеченных пар. Остальные три пары из 15 размечены как спорные и в расчёт точности не входят.
