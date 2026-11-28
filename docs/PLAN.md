# Platybus — концепция и план проекта

> Компактная data-платформа «всё в одном»: объектное хранилище S3, аналитические
> реляционные таблицы (lakehouse), ETL и дашборды. Разворачивается одной командой,
> а внешние хранилища подключаются по URL.

---

## 1. Идея и позиционирование

**Проблема.** Чтобы поднять даже учебный стек «данные → витрины → графики», нужно
собрать зоопарк: MinIO + Postgres/ClickHouse + Airflow + dbt + Superset. Это
десятки контейнеров, гигабайты RAM и день на настройку.

**Решение.** Platybus — один Python-пакет и один CLI, который поднимает
минимальный, но настоящий lakehouse:

| Слой | Что делает | На чём построено |
|---|---|---|
| **Storage** | S3-совместимое объектное хранилище (встроенное или внешнее) | SeaweedFS (full) / локальная FS (lite), доступ через `obstore`/`fsspec` |
| **Tables** | Реляционные аналитические таблицы с ACID, time travel, схемой | DuckDB + **DuckLake** (данные в Parquet на S3, каталог в Postgres/SQLite) |
| **ETL** | Извлечение из источников + SQL-модели в стиле dbt + расписание | Свой декларативный движок на YAML/SQL/Jinja, APScheduler |
| **Dashboards** | Дашборды «как код» (YAML + SQL) и SQL-редактор в UI | FastAPI + React/Vite + Apache ECharts |
| **Connectors** | Подключение внешних источников/хранилищ по URL | Реестр `scheme://` → коннектор; DuckDB-расширения `postgres`, `mysql`, `sqlite`, `httpfs` |

**Метафора.** Утконос — «собран из разных животных», как и платформа, собранная
из разных слоёв. Хвост — шина данных (bus), по которой бегут пакеты.

**Целевой пользователь:** аналитик/инженер, которому нужно за 5 минут получить
рабочий lakehouse локально или на одной VM; студент; команда для прототипа.

**Не-цели (явно):** распределённые вычисления (Spark/Trino), multi-tenant SaaS,
замена Airflow для сотен DAG-ов, петабайты.

---

## 2. Пользовательский опыт (UX) — «как с dbt/airflow»

```bash
uv tool install platybus          # или pipx install platybus
platybus init my-lake             # скаффолд проекта
cd my-lake
platybus up                       # full: docker compose (SeaweedFS + Postgres-каталог + сервер)
platybus up --lite                # lite: без Docker, один процесс, локальная FS + SQLite-каталог

platybus connect add shop "postgres://analyst:${PG_PASS}@db.local:5432/shop"
platybus connect add ext  "s3://partner-bucket/exports?endpoint=https://s3.example.com&region=eu-1"
platybus connect test shop

platybus run orders               # запустить пайплайн
platybus sql "select * from marts.sales_daily limit 10"
platybus open                     # открыть UI (http://localhost:8765)
platybus down
```

### Структура пользовательского проекта (создаётся `init`)

```
my-lake/
├── platybus.yml          # настройки проекта: режим, порты, хранилище, каталог
├── connections.yml       # подключения по URL, поддержка ${ENV_VAR}
├── pipelines/
│   └── orders.yml        # extract + transform + schedule
├── models/
│   ├── staging/stg_orders.sql
│   └── marts/sales_daily.sql
├── dashboards/
│   └── sales.yml
├── seeds/                # CSV, загружаемые как таблицы
└── .platybus/            # локальное состояние (gitignored): lite-данные, логи, runs
```

### Пример пайплайна

```yaml
# pipelines/orders.yml
name: orders
schedule: "0 * * * *"            # cron; опционально
extract:
  - from: shop                   # имя подключения из connections.yml
    query: select * from public.orders
    into: raw.orders
    mode: incremental            # full | append | incremental | merge
    cursor: updated_at
    key: id
  - from: https://example.com/fx_rates.csv
    into: raw.fx_rates
    mode: full
transform:
  select: [staging.*, marts.sales_daily]
checks:
  - model: marts.sales_daily
    not_null: [day, revenue]
    unique: [day]
```

### Пример модели

```sql
-- models/marts/sales_daily.sql
{{ config(materialized='table') }}
select date_trunc('day', o.created_at) as day,
       sum(o.amount * fx.rate)         as revenue
from {{ ref('stg_orders') }} o
join {{ source('raw', 'fx_rates') }} fx using (currency)
group by 1
```

### Пример дашборда

```yaml
# dashboards/sales.yml
title: Sales
refresh: 5m
filters:
  - { name: period, type: daterange, default: last_30_days }
widgets:
  - { type: kpi,  title: Revenue, sql: "select sum(revenue) from marts.sales_daily where day between :period_from and :period_to" }
  - { type: line, title: Daily revenue, sql: "select day, revenue from marts.sales_daily where day between :period_from and :period_to", x: day, y: revenue }
  - { type: table, title: Top customers, sql_file: queries/top_customers.sql }
```

---

## 3. Архитектура (кратко)

Подробно — в [ARCHITECTURE.md](ARCHITECTURE.md).

```
            ┌───────────────────── platybus (Python) ─────────────────────┐
  CLI  ───▶ │ config → deploy(lite|full) → server (FastAPI) ─▶ web UI     │
            │                         │                                     │
            │   connectors (URL) ──▶ etl runner ──▶ engine (DuckDB pool)   │
            │                         │                  │                  │
            │                    scheduler          catalog (DuckLake)      │
            └─────────────────────────┼──────────────────┼──────────────────┘
                                      ▼                  ▼
                           object store (S3)      catalog DB
                        SeaweedFS | local FS | ext   Postgres | SQLite
```

Ключевые решения (фиксируются в `docs/adr/`):

1. **DuckDB + DuckLake** как движок и табличный формат. Данные — Parquet в S3,
   метаданные — в SQL-базе. Это даёт ACID, снапшоты, time travel и
   *одновременную работу нескольких процессов* (в отличие от одного `.duckdb` файла).
   Формат спрятан за интерфейсом `TableFormat`, чтобы можно было добавить Iceberg.
2. **SeaweedFS** как встроенный S3 в full-режиме (Apache-2.0, лёгкий, один бинарь).
   MinIO не выбран из-за AGPL и того, что community-версия ушла в режим поддержки
   без готовых сборок. Любой внешний S3 подключается по URL.
3. **Два режима развёртывания** с одинаковым API: `lite` (один процесс, ноль
   зависимостей — для демо, тестов, ноутбука) и `full` (docker compose — «как в проде»).
4. **Всё как код**: подключения, пайплайны, модели, дашборды — YAML/SQL в git.
   UI читает и (опционально) пишет эти же файлы.
5. **Коннекторы по URL-схеме**: `postgres://`, `mysql://`, `sqlite:///`, `s3://`,
   `gs://`, `https://…csv|parquet|json`, `file://`. Добавить коннектор = один модуль
   + регистрация схемы.

---

## 4. Технологический стек

| Область | Выбор | Почему |
|---|---|---|
| Язык | Python 3.12+ | экосистема данных, DuckDB, быстрый старт |
| Пакеты/сборка | `uv`, `hatchling` | скорость, lock-файл, `uv tool install` |
| CLI | Typer + Rich | автоген help, красивый вывод |
| Конфиги | Pydantic v2 + PyYAML, `${ENV}`-интерполяция | валидация и JSON Schema для IDE |
| Движок | DuckDB (+ `ducklake`, `httpfs`, `postgres`, `mysql`, `sqlite`) | встраиваемый OLAP |
| Шаблоны SQL | Jinja2 + sqlglot (разбор зависимостей, линт) | dbt-подобный опыт |
| Планировщик | APScheduler 3 | встраиваемый cron |
| API | FastAPI + uvicorn, OpenAPI → TS-клиент | типобезопасный фронт |
| Web UI | React 19 + Vite + TypeScript, TanStack Query, Monaco, ECharts | SQL-редактор и графики |
| Хранилище | SeaweedFS (full), локальная FS (lite), `obstore` | S3-API |
| Каталог | Postgres 16 (full), SQLite (lite) | DuckLake metadata |
| Логи | structlog (JSON в full-режиме) | |
| Качество | ruff, mypy (strict), pytest, testcontainers, Playwright (e2e), eslint | |
| CI/CD | GitHub Actions, PyPI trusted publishing, GHCR-образ | |
| Docs | mkdocs-material на GitHub Pages | |

---

## 5. Структура репозитория

```
platybus/
├── src/platybus/
│   ├── cli/            # Typer-приложение: init, up, down, connect, run, sql, open, status
│   ├── config/         # Pydantic-модели platybus.yml, connections.yml, pipelines, dashboards
│   ├── storage/        # ObjectStore: local | s3 (obstore), управление бакетами
│   ├── catalog/        # DuckLake: attach, схемы, снапшоты, TableFormat-интерфейс
│   ├── engine/         # пул DuckDB-сессий, лимиты, отмена запросов, Arrow-результаты
│   ├── connectors/     # base.py, registry.py, postgres.py, mysql.py, sqlite.py, s3.py, http.py, file.py
│   ├── etl/            # спеки, runner, режимы загрузки, watermarks, DAG моделей, checks
│   ├── scheduler/      # расписания, история запусков (таблица platybus_meta.runs)
│   ├── dashboards/     # спеки дашбордов, биндинг параметров, кэш результатов
│   ├── server/         # FastAPI: routers/, schemas/, раздача собранного web/
│   ├── deploy/         # lite-супервизор, генерация docker compose, healthchecks
│   └── templates/      # скаффолд для `platybus init`
├── web/                # React UI
├── tests/{unit,integration,e2e}/
├── examples/jaffle-shop/   # демо-проект с данными
├── docker/             # Dockerfile, compose.yml.j2
├── docs/               # PLAN, ARCHITECTURE, adr/, пользовательская документация
└── assets/             # логотип
```

---

## 6. Дорожная карта (milestones)

> Агенты отмечают `[x]` у выполненных пунктов в том же коммите, где пункт сделан.

Оценки — для одного разработчика в режиме пет-проекта (~10–15 ч/нед).
Каждый milestone заканчивается зелёным CI и обновлённым README.

### M0. Фундамент (1 нед)
- [x] `pyproject.toml` (uv, hatchling), `src/`-layout, ruff/mypy/pytest, pre-commit.
- [x] GitHub Actions: lint → typecheck → unit tests (Linux/macOS/Windows).
- [x] Typer-скелет: `platybus --version`, `platybus init` (копирует шаблон).
- [x] Pydantic-модели `platybus.yml` / `connections.yml`, `${ENV}`-интерполяция, JSON Schema (`platybus dev schema`).
- [x] Базовые контракты: `platybus.errors` (`PlatybusError` и наследники), `platybus.config.secrets.mask()`, structlog-логирование.
- **Готово, когда:** `uv tool install .` → `platybus init demo` создаёт валидный проект.

### M1. Хранилище и каталог (1–2 нед)
- [x] `ObjectStore`-интерфейс, реализации `LocalStore` и `S3Store`.
- [x] DuckLake: attach каталога (SQLite/Postgres) с `DATA_PATH` на store.
- [x] `platybus sql "..."` в lite-режиме: create table / insert / select / time travel.
- [x] `platybus_meta` схема: служебные таблицы (runs, watermarks).
- **Готово, когда:** в lite-режиме таблица создаётся, данные лежат Parquet-ом в `.platybus/data`, `AT (VERSION => n)` работает.

### M2. Движок и API (1–2 нед)
- [x] Пул DuckDB-соединений, таймауты, лимит строк, отмена, результат в Arrow → JSON/CSV/Parquet.
- [x] FastAPI: `/api/sql`, `/api/catalog` (схемы/таблицы/колонки/снапшоты), `/api/health`.
- [x] `platybus up --lite` поднимает сервер; `platybus dev openapi` → `web/src/api` (openapi-typescript).
- **Готово, когда:** `curl -X POST /api/sql` возвращает данные; каталог браузится через API.

### M3. Коннекторы по URL (2 нед)
- [x] `Connector` протокол: `test()`, `list_objects()`, `read(query|path) -> RecordBatchReader`, `attach(duckdb)`.
- [x] Реестр схем, `ParsedUrl` (query-параметры → опции), `ConnectorDependencyError`, маскирование секретов в логах.
- [x] Реализации: `postgres`, `mysql`, `sqlite`, `s3`/`gs` (через httpfs + secrets), `https` (csv/parquet/json), `file`.
- [x] `platybus connect add|list|test|rm`.
- [x] Интеграционные тесты через testcontainers (Postgres, MySQL, SeaweedFS).
- **Готово, когда:** внешние Postgres и S3 подключаются одной строкой и читаются через `platybus sql`.

### M4. ETL (2–3 нед)
- [x] Спеки пайплайнов; режимы `full | append | incremental | merge` (MERGE INTO в DuckLake).
- [x] Watermarks для инкрементов, идемпотентность, ретраи.
- [x] Модели: Jinja (`ref`, `source`, `config`, `var`), DAG по `ref`, топосортировка, `select`-синтаксис (`staging.*`, `+model`).
- [x] Материализации `view | table | incremental`. Seeds из CSV.
- [x] Checks: `not_null`, `unique`, `accepted_values`, произвольный SQL.
- [x] Планировщик + история запусков + логи; `platybus run`, `platybus runs`.
- [x] Демо-проект `examples/jaffle-shop` и `platybus init --example jaffle-shop`.
- **Готово, когда:** демо-пайплайн jaffle-shop инкрементально грузит данные из Postgres и строит витрины по расписанию.
  _Проверено:_ `jaffle` работает по расписанию в `up --lite`; инкрементальная загрузка из Postgres (`pipelines/jaffle_pg.yml`) покрыта интеграционным тестом `tests/integration/etl/test_jaffle_pg.py` (дельта + upsert + watermark).

### M5. Web UI и дашборды (2–3 нед)
- [x] Layout: Каталог · SQL-редактор (Monaco, автодополнение по каталогу) · Пайплайны/запуски · Дашборды.
- [x] Рендер дашбордов из YAML: `kpi`, `line`, `bar`, `area`, `pie`, `table`, `markdown`; фильтры; кэш.
- [x] Светлая/тёмная тема, брендинг Platybus.
- [x] Сборка web встраивается в wheel (`server` раздаёт статику).
- **Готово, когда:** `platybus up --lite && platybus open` показывает демо-дашборд с живыми данными.

### M6. Развёртывание одной командой (1–2 нед)
- [x] Dockerfile (multi-stage: web build → python slim), образ в GHCR.
- [x] `platybus up` генерирует `compose.yml` из шаблона: `seaweedfs`, `postgres` (каталог), `platybus` (server+scheduler); healthchecks, volumes, авто-создание бакета.
- [x] `platybus status | logs | down [--volumes]`.
- **Готово, когда:** на чистой машине с Docker `uv tool install platybus && platybus init x && cd x && platybus up` → рабочий UI < 2 мин.

### M6.5. Плагинная архитектура и настройка из UI
> Добавлено после MVP: ядро должно оставаться лёгким, гибким и модульным ([ADR 0004](adr/0004-plugin-architecture.md)).
- [x] Контракты плагинов и обнаружение через entry points `platybus.plugins`; секция `plugins:` в `platybus.yml`, `plugins.yml` для выбора из UI; `platybus plugins`.
- [x] Коннекторы вынесены в плагины: `postgres`, `mysql`, `sqlite`, `files` (S3, GCS, HTTP, локальные); новый плагин `clickhouse`.
- [x] Движки трансформаций — плагины: `dbt` (по умолчанию) и `sql` (прежний встроенный движок моделей).
- [x] Дашборды — плагины: `native` (YAML + ECharts), webview `superset` и `redash`.
- [x] UI: добавление и удаление источников через формы от плагинов, страница Plugins (выбор движка, провайдеров, настройки), вкладки провайдеров дашбордов, уменьшенный масштаб интерфейса.
- [x] Секреты из UI сохраняются в `.env`; API без токена отвечает только на localhost и `server.allowed_hosts`.
- **Готово, когда:** источник подключается из интерфейса, движок моделей и провайдер дашбордов выбираются без правки кода ядра.

### M6.6. Хаб проектов, хранилища на выбор, песочница
> Первая версия Platybus как хаба дата-платформ в духе Google Cloud ([ADR 0005](adr/0005-hub-projects-stores.md)).
- [x] Хаб проектов: `platybus hub init`, «Создать проект» (CLI, API `POST /api/projects`, мастер в UI) с хранилищем, движком трансформаций, источниками и набором данных; API проекта под `/api/projects/{id}/…`, каталог сервисов `/api/services`.
- [x] Хранилища как плагины (`stores.yml`, несколько хранилищ на проект, кросс-запросы): DuckLake, DuckDB, нативный Apache Iceberg (REST-каталог), PostgreSQL как DWH; возможности хранилища (`replace_table`, `views`, `merge`, `snapshots`) учитываются пайплайнами и моделями.
- [x] dbt на любом хранилище с `attach_sql()` (проверено на PostgreSQL), пароли не пишутся на диск.
- [x] Песочница: тестовые контейнеры S3, Postgres (база `shop` с данными), ClickHouse, Iceberg REST — `platybus sandbox`, `/api/sandbox`, пресеты «Use sandbox» в формах.
- [x] Тестовые наборы данных (плагин `samples`): `tpch`, `jaffle_shop`, `web_events`, `taxi_trips`.
- [x] Веб-консоль хаба: список проектов, мастер создания, страницы проекта Overview / Ingestion / Transform / Store / SQL / Dashboards / Sample data / Files / Settings, страницы Sandbox и Services.
- **Готово, когда:** из UI создаётся проект на Iceberg или Postgres с данными из песочницы, ingestion-задача и модели запускаются, результат виден в каталоге и SQL.

### M7. Полировка для портфолио (1–2 нед)
- [x] Документация mkdocs-material + GitHub Pages (`mkdocs.yml`, workflow `docs.yml`), quickstart, гайды по хранилищам и коннекторам.
- [x] Демо-GIF в README, бейджи (CI, docs, PyPI, Python, license); бейдж coverage — когда появится сервис покрытия.
- [x] Бенчмарк TPC-H SF1 и SF0.1 (`scripts/benchmark.py`, [benchmark.md](benchmark.md)): загрузка 26,7 с, 22 запроса 3,05 с, пик памяти 1,7 ГБ.
- [x] CHANGELOG, release-please, workflow релиза: PyPI через Trusted Publishing и образ в GHCR ([releasing.md](releasing.md)).
- [x] Релиз `v0.1.0` на GitHub: тег, GitHub Release с пакетами, образ в GHCR.
- [ ] Пакеты `v0.1.0` на PyPI (`publish-pypi.yml` после настройки токена или trusted publishers) и сайт документации на Pages.
- [x] Закрыты известные пробелы после M6.6: атомарная пересборка и dbt на Iceberg, проверка Polaris (OAuth2), типы PostgreSQL, изоляция проектов в песочнице, переподключение при смене URL, черновик мастера и защита правок в UI, e2e-тесты на Playwright.
- **Готово, когда:** `pip install platybus` ставит релиз с PyPI, сайт документации открывается, образ тянется из GHCR.

### M8.1. ИИ-ассистент, скиллы и MCP
> [ADR 0006](adr/0006-assistant-skills-mcp.md).
- [x] Чат с ассистентом в проекте и боковая панель: каталог, read-only SQL, логи запусков и сервера, создание дашбордов (если разрешено в проекте).
- [x] Провайдеры-плагины: Anthropic, OpenAI-совместимый (OpenAI, OpenRouter, vLLM, LM Studio), Ollama; ключи только в `.env`.
- [x] Скиллы (`skills/<имя>/SKILL.md`) и маркетплейс: встроенный набор из плагина `skills` и удалённый индекс.
- [x] MCP-сервер: `platybus mcp` (stdio) и `/mcp/{project}` (Streamable HTTP) с теми же инструментами.
- [ ] Проверка провайдеров на живых API (сейчас — на записанных потоках и мок-сервере).
- **Готово, когда:** вопрос в чате приводит к SQL-запросу и сохранённому дашборду, а те же инструменты доступны из Claude Desktop или Cursor по MCP.

### M8. Stretch goals (по желанию)
- ~~**MCP-сервер** `platybus mcp`~~ — сделано в M8.1.
- Базовая аутентификация (токены) и read-only роли.
- Lineage-граф моделей в UI (из DAG + sqlglot column-level lineage).
- ~~Iceberg как второй `TableFormat`~~ — сделано в M6.6 (плагин `iceberg`).
- Postgres wire-протокол или Arrow Flight SQL для внешних BI (Metabase, Superset).
- Python-шаги в пайплайнах, интеграция с `dlt` для SaaS-источников.
- Helm-чарт для Kubernetes.

**Итого MVP (M0–M6): ~11–16 недель.**

---

## 7. Качество и инженерные практики

- Тестовая пирамида: unit (без сети/Docker) → integration (testcontainers, маркер `integration`) → e2e (Playwright против `up --lite`).
- Покрытие ≥ 80% для `config`, `connectors`, `etl`.
- mypy strict, ruff (включая `S` security-правила), никаких секретов в логах.
- ADR для каждого архитектурного решения (`docs/adr/NNNN-*.md`).
- Conventional Commits, одна фича — одна ветка/PR, CHANGELOG автоматически.

---

## 8. Риски и как их снижать

| Риск | Снижение |
|---|---|
| DuckLake молодой, API меняется | Интерфейс `TableFormat`, пин версии DuckDB, интеграционные тесты на каталог |
| DuckDB — одна машина | Это осознанный скоуп; документировать лимиты, M8 — внешние движки через коннекторы |
| Windows/macOS отличия (пути, Docker) | CI-матрица на 3 ОС для unit-тестов, `pathlib` везде |
| Scope creep | Строгие «Готово, когда» у каждого milestone; stretch — только после v0.1.0 |
| Секреты в `connections.yml` | Только `${ENV}`, `.env` в `.gitignore`, маскирование в логах и API |

---

## 9. Что покажет проект в портфолио

- Проектирование системы из нескольких слоёв с чёткими интерфейсами.
- Современный data-стек: lakehouse, Parquet, DuckDB, S3, инкрементальный ETL.
- Продуктовое мышление: DX «одной командой», всё-как-код, документация.
- Fullstack: Python API + React UI, Docker, CI/CD, публикация пакета.
