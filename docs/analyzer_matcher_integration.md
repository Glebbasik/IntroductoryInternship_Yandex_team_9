# Проверка актуального matcher

Используйте один и тот же набор карточек для отбора, классификации и оценки.
По умолчанию читается CSV. Для подготовленного JSON передайте всем скриптам
`--cards output/prepared/cards.json`.

- Числовые ID переводятся в URL. В режиме JSON ID уже равны URL.
- Метка `same_branch` переводится в `duplicate`. Поддерживаются также старые
  `same_location` и `unclear`.
- Техническая ошибка с полем `error` исключается из подсчёта ответов модели.
  Метка и объяснение модели сохраняются в диагностике.
- Кроме общих метрик отдельно выводятся результаты без трёх контрольных пар.

## Команды

```bash
poetry run python -m scripts.run_candidates
poetry run python -m scripts.run_matcher_evaluation
```

Первый запуск создаёт полный candidates.jsonl, второй проверяет отбор без модели.
Если команда уже получила predictions.jsonl, используйте его только вместе
с candidates.jsonl и исходным CSV того же запуска (не смешивайте снимки):

```bash
poetry run python -m scripts.run_matcher_evaluation --predictions output/candidates/predictions.jsonl
```

Чтобы сэкономить время при наличии запущенной Ollama, можно проверить только
контрольные пары, которые прошли общий отбор:

```bash
poetry run python -m scripts.run_matcher_evaluation --classify-gold
```

Создаются отдельные gold_requests.jsonl и gold_predictions.jsonl в каталоге
output/candidates. Полный predictions.jsonl не перезаписывается. Отсутствие
ответов не превращается в отрицательный или неопределённый ответ модели.
Для графа в дальнейшем понадобится общий прогон, не только gold.

Отчёт: output/analyzer/matcher_report.json.
Для проверки связей добавьте `--components output/graph/components.json`.
Поддерживаются и списки ID, и объекты графа с полем `card_ids`.

Если Poetry недоступен, но зависимости установлены в Python, команды
python -m scripts... работают напрямую.

## Тесты без сторонних зависимостей

```bash
python -m unittest discover -s tests -p test_analyzer.py -v
python -m unittest discover -s tests -p test_matcher_output.py -v
```

Второй набор тестирует преобразование ID, меток, ошибку API, исключение
контрольных пар из отдельной оценки и обнаружение устаревшего снимка.
