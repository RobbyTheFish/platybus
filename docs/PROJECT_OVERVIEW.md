# Platybus — обзор проекта: структура и функции

> Состояние на ветке `feat/mvp` (версия `0.1.0.dev0`): реализованы milestones M0–M6 из
> [PLAN.md](PLAN.md). Этот документ — карта проекта: что где лежит и что умеет.
> Справочники по отдельным темам: [cli.md](cli.md), [pipelines.md](pipelines.md),
> [models.md](models.md), [dashboards.md](dashboards.md), [deployment.md](deployment.md),
> [connectors/](connectors/), архитектурные правила — [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Что это

Platybus — компактная data-платформа «всё в одном»: один Python-пакет и один CLI, которые
поднимают настоящий lakehouse.

| Слой | Что делает | На чём построено |
|---|---|---|
| Хранилище | Объектное хранилище для данных озера | Локальная папка (lite) или S3: SeaweedFS / любой внешний S3 (full) |
| Таблицы | Реляционные аналитические таблицы с ACID, снапшотами и time travel | DuckDB + DuckLake: данные в Parquet, каталог в SQLite или Postgres |
| Коннекторы | Внешние системы подключаются одной строкой-URL | Расширения DuckDB: `postgres`, `mysql`, `sqlite`, `httpfs` |
| ETL | Загрузка из источников, SQL-модели в стиле dbt, проверки качества, расписание | Собственный движок на YAML + SQL + Jinja, APScheduler |
| API | HTTP API для SQL, каталога, пайплайнов, дашбордов, подключений | FastAPI + uvicorn |
| UI | Каталог, SQL-редактор, пайплайны, дашборды | React 19 + Vite + TypeScript, Monaco, ECharts |
| Развёртывание | `platybus up` (Docker) или `platybus up --lite` (без Docker) | docker compose, шаблон Jinja |

Всё описывается кодом: подключения, пайплайны, модели и дашборды — это YAML/SQL-файлы в
проекте пользователя, которые хранятся в git.

## 2. Быстрый запуск

```bash
uv sync --all-extras                       # зависимости
cd web && npm ci && npm run build && cd .. # собрать UI (попадает в src/platybus/server/static/)

uv run platybus init .tmp/demo --example jaffle-shop --force
cd .tmp/demo
uv run platybus up --lite -d               # сервер в фоне, http://127.0.0.1:8765
uv run platybus run jaffle                 # seeds → модели → проверки
uv run platybus sql "select * from marts.orders_daily order by day desc limit 7"
uv run platybus open                       # открыть UI
uv run platybus down                       # остановить
```

Полный режим (нужен Docker): `uv run platybus up --build` из исходников — поднимает
SeaweedFS, Postgres и контейнер Platybus примерно за 15 секунд при готовом образе.

## 3. Два режима работы

| | lite (`platybus up --lite`) | full (`platybus up`) |
|---|---|---|
| Хранилище | папка `.platybus/data` | контейнер SeaweedFS, бакет `platybus` |
| Каталог | SQLite `.platybus/catalog.sqlite` (режим WAL) | контейнер Postgres 16 |
| Процессы | один процесс: API + планировщик + UI | контейнер `platybus` + инфраструктура |
| Секреты | не нужны | генерируются в `.platybus/full.env`, в `compose.yml` только ссылки |
| Назначение | ноутбук, демо, тесты, CI | одна VM, «как в проде» |

API и поведение в обоих режимах одинаковые. Адреса хранилища и каталога определяются так:
переменные окружения `PLATYBUS_STORAGE_URL` / `PLATYBUS_CATALOG_URL` → `platybus.yml` →
встроенные lite-значения (`config/runtime.py`).

**Как CLI находит сервер** ([ADR 0003](adr/0003-cli-routes-through-running-server.md)):
`platybus up` записывает `.platybus/server.json`. Команды `sql`, `run`, `runs`, `pipelines`,
`compile`, `connect test` сначала проверяют `GET /api/health`; если сервер проекта жив —
работают через его HTTP API, иначе открывают озеро в своём процессе (флаг `--local`
включает это принудительно).

## 4. Структура репозитория

```
dataplatform/
├── src/platybus/            # Python-пакет (≈11 000 строк)
├── web/                     # React-интерфейс (≈4 300 строк TS/TSX)
├── tests/                   # unit и интеграционные тесты (≈5 350 строк)
├── examples/jaffle-shop/    # демо-проект, копируется `init --example jaffle-shop`
├── docker/Dockerfile        # многоэтапный образ: сборка web → сборка пакета → runtime
├── scripts/                 # generate_jaffle_seeds.py — генератор демо-данных
├── docs/                    # документация, ADR, план
├── .github/workflows/       # ci.yml (lint, mypy, unit ×3 ОС, integration), docker.yml (образ в GHCR)
├── assets/logo.png          # логотип
├── pyproject.toml, uv.lock  # зависимости и сборка (hatchling), настройки ruff/mypy/pytest
├── AGENTS.md, CLAUDE.md     # инструкции для агентов-разработчиков
└── README.md, LICENSE (MIT)
```

## 5. Пакет `src/platybus/` по модулям

Направление зависимостей: `config` → `storage` → `catalog` → `engine` → `etl` /
`dashboards` → `scheduler` → `server` / `cli`. `cli` и `server` — тонкие адаптеры без
бизнес-логики; любой доступ к DuckDB идёт только через `engine`.

### 5.1 Общие модули верхнего уровня

| Файл | Назначение |
|---|---|
| `errors.py` | Иерархия ошибок `PlatybusError`: у каждой есть код, HTTP-статус и код выхода CLI (`ConfigError`, `NotFoundError`, `QueryError`, `QueryTimeoutError`, `ConnectorError`, `PipelineError`, `CheckFailedError`, `DeployError` и др.) |
| `log.py` | Настройка structlog: консольный вывод или JSON (`PLATYBUS_LOG_FORMAT=json`), уровень из `PLATYBUS_LOG_LEVEL` |
| `sqlutil.py` | Экранирование SQL: `quote_ident`, `quote_qualified`, `quote_literal`, `split_qualified` |
| `scaffold.py` | Создание проекта для `platybus init`: копирует шаблон или пример, подставляет имя проекта |
| `client.py` | Единый клиент для CLI: `LocalClient` (движок в процессе) и `RemoteClient` (HTTP API работающего сервера) |
| `__main__.py` | Запуск через `python -m platybus` |

### 5.2 `config/` — конфигурация (≈1 200 строк)

| Файл | Назначение |
|---|---|
| `project.py` | Модель `platybus.yml`: `name`, `server` (host, port, token), `storage.url`, `catalog.url`/`name`, `engine` (пул, потоки, лимит памяти, таймаут, лимит строк), `scheduler` (enabled, timezone), `vars` |
| `connections.py` | Модель `connections.yml`: имя → URL или объект `{url, description}`. Ссылки `${ENV}` раскрываются только при использовании подключения |
| `pipelines.py` | Спецификация пайплайна (`pipelines/*.yml`): seeds, extract, transform, checks, schedule |
| `dashboards.py` | Спецификация дашборда (`dashboards/*.yml`): фильтры и семь типов виджетов |
| `env.py` | Подстановка `${VAR}`, `${VAR:-default}`, экранирование `$${VAR}`; чтение `.env` |
| `secrets.py` | `mask()` — скрывает пароли и токены в URL, DSN и текстах ошибок; `redact()` — дополнительно вырезает известные значения секретов |
| `loader.py` | Поиск `platybus.yml` вверх по дереву, загрузка проекта (`Project`), понятные сообщения об ошибках YAML и валидации |
| `runtime.py` | Определение режима и адресов хранилища/каталога |
| `schema.py` | Экспорт JSON Schema для `platybus`, `connections`, `dashboard`, `pipeline` |

Значения по умолчанию: порт `8765`, хост `127.0.0.1`, пул из 4 соединений, таймаут запроса
60 с, лимит 10 000 строк, планировщик включён, часовой пояс UTC, имя каталога `lake`.

### 5.3 `storage/` — объектное хранилище

Протокол `ObjectStore` (`put`, `get`, `exists`, `delete`, `list`, `ensure`, `location`) и
две реализации: `LocalStore` (папка на диске, атомарная запись) и `S3Store` (через
`obstore`). URL для S3: `s3://bucket/prefix?endpoint=…&region=…&key_id=…&secret=…&url_style=path`;
учётные данные можно брать из `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`.

Раскладка внутри хранилища: `lake/` (Parquet-файлы DuckLake), `staging/`, `exports/`.

### 5.4 `catalog/` — табличный формат

- `base.py` — протокол `TableFormat` (`attach`, `bootstrap`, `snapshots`) и тип `Snapshot`.
  Формат спрятан за интерфейсом, чтобы позже добавить Iceberg.
- `ducklake.py` — `DuckLakeFormat`: ставит расширения DuckDB, настраивает доступ к S3
  через `CREATE SECRET`, подключает каталог (SQLite или Postgres) с `DATA_PATH` в
  хранилище. Inlining мелких вставок отключён, поэтому данные всегда ложатся Parquet-ом.
  Создаёт схемы `raw`, `staging`, `marts`, `platybus_meta`.
- `meta.py` — служебные таблицы `platybus_meta.runs` (история запусков) и
  `platybus_meta.watermarks` (отметки инкрементальных загрузок).

### 5.5 `engine/` — движок DuckDB

- `core.py` — класс `Engine`: один экземпляр DuckDB, пул соединений, для каждого запроса
  таймаут, лимит строк и отмена по `query_id`; режим только для чтения
  (`read_only=True`); ленивое подключение внешних источников, упомянутых в SQL.
- `result.py` — `QueryResult`: таблица Arrow, колонки с типами, признак усечения, время.
- `serialize.py` — вывод результата в JSON, CSV и Parquet.
- `introspect.py` — обзор каталога: схемы, таблицы и представления, колонки.

### 5.6 `connectors/` — подключения по URL (≈1 900 строк)

Контракт в `base.py`: `Connector` (`test`, `attach`, `source_sql`, `read`, `list_objects`),
`ParsedUrl`, `ReadRequest`, `CursorFilter`, `ConnectionCheck`, `ConnectorDependencyError`.
Реестр схем — `registry.py`; `refs.py` находит, какие подключения упомянуты в SQL.

| Схема URL | Модуль | Особенности |
|---|---|---|
| `postgres://`, `postgresql://` | `postgres.py` | Подключается только на чтение под именем подключения; запросы выполняются на стороне источника, фильтр инкремента передаётся туда же |
| `mysql://`, `mariadb://` | `mysql.py` | То же для MySQL/MariaDB |
| `sqlite:///путь` | `sqlite.py` | Локальный файл SQLite, типы колонок сохраняются |
| `s3://`, `gs://`, `gcs://` | `s3.py` | Секрет ограничен бакетом и префиксом; чтение CSV/Parquet/JSON; для GCS — только HMAC-ключи |
| `http://`, `https://` | `http.py` | Файлы CSV/Parquet/JSON по ссылке |
| `file://` | `file.py` | Локальные файлы, относительные пути считаются от корня проекта |

`manage.py` — сервис управления `connections.yml`: добавление и удаление построчно (с
сохранением комментариев), список, проверка доступности. После `connect add` таблицы
источника доступны в SQL как `<подключение>.<схема>.<таблица>`.

### 5.7 `etl/` — пайплайны и модели (≈2 100 строк)

Порядок выполнения пайплайна: **seeds → extract → модели → проверки**.

| Файл | Назначение |
|---|---|
| `specs.py` | Поиск и загрузка `pipelines/*.yml` |
| `materialize.py` | Seeds: CSV из `seeds/` → таблицы `raw.<имя>`; материализации моделей `view`, `table`, `incremental` |
| `extract.py` | Загрузка из коннекторов в таблицы озера в одном из четырёх режимов, повторы при сбоях |
| `watermarks.py` | Отметки инкремента в `platybus_meta.watermarks` |
| `models.py` | Поиск `models/**/*.sql`, рендер Jinja в песочнице: `ref()`, `source()`, `config()`, `var()`, `is_incremental()`, `this` |
| `dag.py` | Граф моделей: поиск циклов, топологический порядок, выбор моделей |
| `checks.py` | Проверки качества: `not_null`, `unique`, `accepted_values`, произвольный SQL; серьёзность `error` или `warn` |
| `runner.py` | Запуск пайплайна, пошаговая статистика, блокировка «один запуск на пайплайн» |
| `history.py` | История запусков в `platybus_meta.runs` и состояние текущих запусков |
| `service.py` | Представления пайплайнов, запусков и моделей для API и CLI |

Режимы загрузки (`mode`):

| Режим | Поведение |
|---|---|
| `full` | Таблица пересоздаётся целиком |
| `append` | Строки дописываются |
| `incremental` | Берутся строки с `cursor` больше сохранённой отметки; при заданном `key` — upsert |
| `merge` | `MERGE INTO` по ключу `key` |

Выбор моделей (`transform.select`, `--select`): `staging.*`, `marts.orders`, `имя`,
`+имя` (с предками), `имя+` (с потомками), `tag:x`, плюс `exclude`. Имя модели — имя
файла, схема — первая папка внутри `models/`.

### 5.8 `scheduler/` — расписание

`service.py` — сервис, который запускается вместе с сервером: cron-расписания пайплайнов
(APScheduler, часовой пояс из `platybus.yml`) и пул рабочих потоков для запусков через
API. Запуски, оставшиеся в статусе `running` после сбоя сервера, при старте помечаются
как упавшие.

### 5.9 `dashboards/` — дашборды как код

- `service.py` — загрузка `dashboards/*.yml`, выполнение запросов виджетов только на чтение.
- `params.py` — привязка параметров: `:name` в SQL превращается в именованный параметр
  DuckDB; строки, комментарии и приведения типов `::` не затрагиваются. Фильтр-период
  `period` даёт `:period_from` и `:period_to`.
- `cache.py` — кэш результатов в памяти; ключ включает номер снапшота озера, поэтому
  новые данные сбрасывают кэш. Время жизни берётся из `refresh`.
- `shaping.py` — подготовка данных под виджет (например, разворот по сериям).

Типы виджетов: `kpi`, `line`, `bar`, `area`, `pie`, `table`, `markdown`.
Типы фильтров: `daterange`, `select`, `text`, `number`. Готовые периоды: `all_time`,
`today`, `last_7_days`, `last_30_days`, `last_90_days`, `last_365_days`, `this_month`,
`this_year`.

### 5.10 `server/` — HTTP API и раздача UI

`app.py` — фабрика приложения FastAPI: единый формат ошибок
`{"error": {"code", "message"}}`, авторизация по Bearer-токену (если задан
`server.token`), запуск фоновых сервисов, раздача собранного UI с fallback для SPA.
`openapi.py` — генерация OpenAPI без запуска сервера. `run.py` — запуск uvicorn.

| Метод и путь | Что делает |
|---|---|
| `GET /api/health` | Состояние, версия, режим, тип каталога, адрес хранилища |
| `POST /api/sql` | Выполнить SQL; `?format=json\|csv\|parquet` |
| `POST /api/queries/{id}:cancel` | Отменить выполняющийся запрос |
| `GET /api/catalog/schemas` | Схемы и число таблиц |
| `GET /api/catalog/tables[?schema=]` | Таблицы и представления |
| `GET /api/catalog/tables/{schema}/{table}` | Таблица с колонками |
| `GET /api/catalog/snapshots[?table=]` | Снапшоты для time travel |
| `GET /api/pipelines`, `GET /api/pipelines/{name}` | Список и описание пайплайнов |
| `POST /api/pipelines/{name}:run` | Поставить запуск в очередь (ответ 202) |
| `GET /api/runs`, `GET /api/runs/{run_id}` | История запусков, шаги и лог |
| `GET /api/models`, `GET /api/models/{schema}/{name}` | Модели, исходный и скомпилированный SQL |
| `GET /api/dashboards`, `GET /api/dashboards/{id}` | Список и спецификация дашбордов |
| `POST /api/dashboards/{id}/widgets/{widget_id}:query` | Данные виджета с фильтрами |
| `GET /api/dashboards/{id}/filters/{name}/options` | Варианты выпадающего фильтра |
| `GET /api/connections`, `GET /api/connections/{name}` | Подключения (URL замаскированы) |
| `POST /api/connections/{name}:test` | Проверка доступности |
| `GET /api/connections/{name}/objects` | Таблицы или объекты источника |

Интерактивная документация API: `/api/docs`.

### 5.11 `deploy/` — развёртывание

- `state.py` — файл `.platybus/server.json` и проверка здоровья сервера.
- `lite.py` — запуск сервера фоновым процессом, остановка, чтение лога.
- `full.py` — полный режим: проверка Docker, генерация учётных данных, рендер
  `compose.yml` из шаблона `templates/compose.yml.j2`, `docker compose up`, ожидание
  готовности, статус сервисов, логи. Сервисы: `seaweedfs`, `seaweedfs-init` (создаёт
  бакет), `postgres`, `platybus`.

### 5.12 `cli/` — команды

| Команда | Что делает |
|---|---|
| `platybus init [DIR] [--example NAME] [--force]` | Создать проект из шаблона или примера |
| `platybus up [--lite] [-d] [--port] [--build] [--image]` | Запустить платформу |
| `platybus down [--volumes]` | Остановить (с `--volumes` — удалить данные full-режима) |
| `platybus status [--json]` | Запущена ли платформа, режим, адрес, сервисы |
| `platybus logs [SERVICE] [-n N] [-f]` | Логи сервера или сервисов compose |
| `platybus open [--print]` | Открыть UI в браузере |
| `platybus sql [QUERY] [-f FILE] [-o table\|json\|csv]` | Выполнить SQL |
| `platybus run PIPELINE [--select] [--full-refresh]` | Запустить пайплайн; код выхода 2 при сбое |
| `platybus runs [list]`, `platybus runs show RUN_ID` | История запусков |
| `platybus pipelines` | Список пайплайнов с расписанием |
| `platybus compile MODEL` | Показать скомпилированный SQL модели |
| `platybus connect add\|list\|test\|rm` | Управление подключениями |
| `platybus dev schema`, `platybus dev openapi` | Экспорт JSON Schema и OpenAPI |

Глобальные флаги: `--version`, `--debug`. Коды выхода: 0 — успех, 1 — ошибка
пользователя или конфигурации, 2 — сбой выполнения. Команды-списки понимают `--json`.

### 5.13 `templates/default/` — шаблон проекта

Файлы, которые копирует `platybus init`: `platybus.yml`, `connections.yml`,
`seeds/orders.csv`, модели `staging/stg_orders.sql` и `marts/sales_daily.sql`, пайплайн
`pipelines/demo.yml`, дашборд `dashboards/sales.yml`. Шаблон рабочий: `platybus run demo`
проходит сразу после `init`.

## 6. Проект пользователя

```
my-lake/
├── platybus.yml          # настройки: сервер, хранилище, каталог, движок, расписание, vars
├── connections.yml       # подключения по URL, секреты через ${ENV}
├── .env                  # значения секретов (в .gitignore)
├── pipelines/*.yml       # seeds + extract + transform + checks + schedule
├── models/<схема>/*.sql  # SQL-модели с Jinja
├── dashboards/*.yml      # дашборды: фильтры и виджеты
├── seeds/*.csv           # CSV, загружаемые как таблицы raw.<имя>
└── .platybus/            # локальное состояние (в .gitignore): данные, каталог, логи, server.json
```

Схемы в озере: `raw` (сырые данные), `staging` (очистка), `marts` (витрины),
`platybus_meta` (служебные таблицы).

## 7. Веб-интерфейс `web/`

Сборка: Vite 6, React 19, TypeScript, TanStack Query, react-router, Monaco (встроен в
бандл, без CDN), ECharts, `marked` + DOMPurify для markdown. Результат `npm run build`
пишется в `src/platybus/server/static/` и попадает в wheel.

| Раздел | Что умеет |
|---|---|
| Dashboards (`/dashboards`) | Список и просмотр дашбордов: панель фильтров, сетка на 12 колонок, автообновление, состояние фильтров в URL |
| Catalog (`/catalog`) | Дерево схем и таблиц, колонки, предпросмотр данных, снапшоты, кнопка «запросить эту версию» |
| SQL (`/sql`) | Редактор Monaco с автодополнением по каталогу, запуск по Ctrl+Enter, отмена, экспорт CSV/Parquet, история запросов |
| Pipelines (`/pipelines`) | Пайплайны с расписанием, «Run now», история запусков с автообновлением, шаги и лог запуска |
| Connections (`/connections`) | Список подключений и кнопка проверки |

Структура `web/src/`:

- `api/` — типизированный клиент: `schema.d.ts` генерируется из `openapi.json`
  (`npm run gen:api`), хуки данных в `api/hooks/`.
- `pages/` — страницы разделов; `components/` — общие компоненты (макет, таблица
  результатов, график, переключатель темы, диалог токена).
- `dashboards/` — панель фильтров, карточка виджета, виджеты по типам, опции графиков.
- `sql/` — редактор, автодополнение, история.
- `theme/`, `styles/` — светлая и тёмная тема на CSS-переменных; графики берут цвета из
  тех же токенов.

Команды: `npm run dev` (dev-сервер с прокси `/api` на `:8765`), `build`, `lint`,
`typecheck`, `test`, `gen:api`.

## 8. Демо-проект `examples/jaffle-shop/`

Классический jaffle-shop на синтетических данных: 100 клиентов, 1 000 заказов, 1 137
платежей за январь–сентябрь 2026.

- Seeds: `raw_customers.csv`, `raw_orders.csv`, `raw_payments.csv`.
- Модели: `staging/stg_customers`, `stg_orders`, `stg_payments` (представления);
  `marts/customers`, `orders`, `orders_daily` (таблицы).
- Пайплайны: `jaffle` (seeds + модели + 18 проверок, расписание раз в час) и `jaffle_pg`
  (инкрементальная загрузка тех же таблиц из Postgres, нужно подключение `shop`).
- Дашборды: `overview` (11 виджетов всех типов, фильтры по периоду и статусу) и
  `customers` (7 виджетов).

## 9. Тесты и качество

| Набор | Где | Объём |
|---|---|---|
| Unit | `tests/unit/` — зеркалит модули пакета | 389 тестов, покрытие 88% |
| Интеграционные (Docker, testcontainers) | `tests/integration/` — Postgres, MySQL, SeaweedFS, озеро на S3 с каталогом в Postgres, `jaffle_pg`, полный режим | 11 тестов |
| Фронтенд | `web/src/**/*.test.ts(x)` — Vitest + Testing Library | 29 тестов |

Команды: `uv run ruff check . && uv run ruff format --check .`, `uv run mypy src` (strict),
`uv run pytest -m "not integration"`, `uv run pytest -m integration`,
`cd web && npm run lint && npm run typecheck && npm test`.

CI (`.github/workflows/ci.yml`): lint → mypy → unit-тесты на Linux/macOS/Windows и
Python 3.12/3.13 → интеграционные на Linux. `docker.yml` собирает образ на PR и публикует
в GHCR для тегов `v*` и ветки main.

## 10. Сборка и поставка

- `uv build` собирает sdist и wheel. В wheel входят шаблон проекта, пример
  `jaffle-shop`, шаблон compose и собранный UI — поэтому UI нужно собрать заранее.
- `docker/Dockerfile` — три этапа: Node 22 собирает `web/`, затем uv собирает пакет в
  venv, затем `python:3.12-slim` с непривилегированным пользователем и предустановленными
  расширениями DuckDB (`ducklake`, `postgres`, `httpfs`, `sqlite`, `mysql`). Образ
  занимает около 820 МБ на диске.

## 11. Безопасность

- Секреты задаются только через `${ENV}` или `.env`; в логах, ответах API и выводе CLI
  они маскируются.
- Запросы дашбордов выполняются только на чтение, значения фильтров передаются как
  параметры, а не подставляются в текст SQL.
- Идентификаторы из конфигов проверяются по шаблону и экранируются.
- Jinja в моделях работает в песочнице.
- API защищается Bearer-токеном, если задан `server.token`; `/api/health` остаётся открытым.

## 12. Известные ограничения и открытые дефекты

Найдены при итоговой проверке, пока не исправлены:

| Серьёзность | Проблема |
|---|---|
| Высокая | `EXPLAIN ANALYZE <запись>` проходит проверку режима «только чтение» и изменяет данные |
| Высокая | Инкрементальная загрузка без `key`: если после неё падает проверка качества, отметка не сдвигается и следующий запуск дублирует строки |
| Высокая | Без токена `/api/sql` открыт полностью; нет проверки заголовка `Host` и предупреждения при запуске на `0.0.0.0` |
| Средняя | Значения `${ENV}` не кодируются при подстановке в URL: пароль с `@` или `/` ломает разбор |
| Средняя | `platybus sql` падает, если в данных или тексте ошибки есть `[...]` |
| Средняя | Если сервер недоступен дольше 1 с, CLI молча открывает отдельное lite-озеро |
| Средняя | После смены URL подключение может остаться привязанным к прежней базе |
| Средняя | `platybus down` в lite-режиме завершает процесс по PID из файла без проверки |

Прочее:

- Образ в GHCR не опубликован: на чистой машине `platybus up` требует `--build` или `--image`.
- Вычисления выполняются на одной машине — это осознанное ограничение DuckDB.
- В lite-режиме нет S3-эндпоинта для внешних инструментов.
- Нет e2e-тестов на Playwright; ролей и прав доступа нет (запланировано в M8).
- M7 не сделан: сайт документации, бенчмарк, релиз на PyPI.
