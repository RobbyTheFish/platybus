# Platybus — обзор проекта: структура и функции

> English version, kept current: [code-map.md](code-map.md).

> Состояние на ветке `feat/mvp` (версия `0.1.0.dev0`): реализованы milestones M0–M6,
> плагинная архитектура (M6.5), хаб проектов с хранилищами на выбор (M6.6) и подготовка
> релиза M7 (сайт документации, бенчмарк, workflow публикации) из
> [PLAN.md](PLAN.md). Этот документ — карта проекта: что
> где лежит и что умеет. Справочники по темам: [cli.md](cli.md),
> [pipelines.md](pipelines.md), [models.md](models.md), [dashboards.md](dashboards.md),
> [deployment.md](deployment.md), [hub.md](hub.md), [stores/](stores/README.md),
> [sandbox.md](sandbox.md), [datasets.md](datasets.md), [ui.md](ui.md),
> [connectors/](connectors/), [plugins/](plugins/README.md);
> архитектурные правила — [ARCHITECTURE.md](ARCHITECTURE.md), решения — [adr/](adr/).

## 1. Что это

Platybus — компактная data-платформа: небольшое ядро и один CLI, которые поднимают
настоящий lakehouse. Всё, что не обязательно каждому, вынесено в **плагины** — отдельные
Python-пакеты, которые ставятся по необходимости ([ADR 0004](adr/0004-plugin-architecture.md)).

| Слой | Что делает | Где живёт |
|---|---|---|
| Хаб | Много проектов на одном сервере; «Создать проект» с хранилищем, движком, источниками и данными; API проекта `/api/projects/{id}/…` ([ADR 0005](adr/0005-hub-projects-stores.md)) | ядро |
| Хранилище | Объектное хранилище для данных озера: локальная папка или S3 | ядро |
| Таблицы | Хранилища проекта (`stores.yml`): DuckLake и DuckDB встроены, Apache Iceberg и PostgreSQL — плагины; несколько хранилищ на проект и запросы между ними | ядро + плагины |
| Песочница | Тестовые контейнеры S3, Postgres, ClickHouse, Iceberg REST одной командой | ядро + плагины |
| Наборы данных | `tpch`, `jaffle_shop`, `web_events`, `taxi_trips` загружаются в любое хранилище | плагин `samples` |
| Пайплайны | Seeds, загрузка из источников, отметки инкремента, проверки качества, расписание, история запусков | ядро |
| API и UI | HTTP API (FastAPI) и веб-интерфейс (React) | ядро |
| Развёртывание | `platybus up` (Docker) или `platybus up --lite` (без Docker) | ядро |
| Коннекторы | Внешние системы по URL: Postgres, ClickHouse, MySQL, SQLite, S3/GCS/HTTP/файлы | плагины |
| Движок моделей | Сборка моделей: **dbt** (по умолчанию) или лёгкий SQL + Jinja | плагины |
| Дашборды | Свои YAML-дашборды либо Superset и Redash во фрейме | плагины |

Всё описывается кодом: подключения, пайплайны, модели, дашборды и выбор плагинов — это
YAML/SQL-файлы в проекте пользователя, которые хранятся в git.

## 2. Быстрый запуск

```bash
uv sync --all-packages --all-extras        # ядро и все плагины из plugins/
cd web && npm ci && npm run build && cd .. # собрать UI (попадает в src/platybus/server/static/)

uv run platybus init .tmp/demo --example jaffle-shop --force
cd .tmp/demo
uv run platybus up --lite -d               # сервер в фоне, http://127.0.0.1:8765
uv run platybus run jaffle                 # seeds → модели (dbt) → проверки
uv run platybus sql "select * from marts.orders_daily order by day desc limit 7"
uv run platybus plugins                    # какие плагины установлены и активны
uv run platybus open                       # открыть UI
uv run platybus down                       # остановить
```

Полный режим (нужен Docker): `uv run platybus up --build` из исходников — поднимает
SeaweedFS, Postgres и контейнер Platybus.

Установка у пользователя: `pip install "platybus[standard]"` — ядро, dbt, нативные
дашборды, коннекторы Postgres и файлов; `platybus[all]` — все плагины репозитория.
Одно ядро без плагинов умеет хранилище, каталог, SQL и пайплайны без моделей.

## 3. Два режима работы

| | lite (`platybus up --lite`) | full (`platybus up`) |
|---|---|---|
| Хранилище | папка `.platybus/data` | контейнер SeaweedFS, бакет `platybus` |
| Каталог | SQLite `.platybus/catalog.sqlite` (режим WAL) | контейнер Postgres 16 |
| Процессы | один процесс: API + планировщик + UI | контейнер `platybus` + инфраструктура |
| Секреты | не нужны | генерируются в `.platybus/full.env`, в `compose.yml` только ссылки |
| Назначение | ноутбук, демо, тесты, CI | одна VM, «как в проде» |

API и поведение одинаковые. Адреса хранилища и каталога: переменные окружения
`PLATYBUS_STORAGE_URL` / `PLATYBUS_CATALOG_URL` → `platybus.yml` → встроенные lite-значения.

**Как CLI находит сервер** ([ADR 0003](adr/0003-cli-routes-through-running-server.md)):
`platybus up` записывает `.platybus/server.json`. Команды `sql`, `run`, `runs`, `pipelines`,
`compile`, `connect test` сначала проверяют `GET /api/health`; если сервер проекта жив —
работают через его HTTP API, иначе открывают озеро в своём процессе (`--local` включает
это принудительно).

## 4. Структура репозитория

```
dataplatform/
├── src/platybus/            # ядро (≈10 400 строк Python)
├── plugins/                 # плагины: по одному пакету uv-workspace на плагин (≈5 700 строк)
│   ├── platybus-dbt/            # transform: dbt (по умолчанию)
│   ├── platybus-sqlmodels/      # transform: SQL + Jinja модели
│   ├── platybus-dashboards/     # dashboards: нативные YAML-дашборды
│   ├── platybus-superset/       # dashboards: Superset во фрейме
│   ├── platybus-redash/         # dashboards: Redash во фрейме
│   ├── platybus-postgres/       # connector
│   ├── platybus-clickhouse/     # connector
│   ├── platybus-mysql/          # connector
│   ├── platybus-sqlite/         # connector
│   └── platybus-files/          # connector: S3, GCS, HTTP(S), локальные файлы
├── web/                     # React-интерфейс (≈8 100 строк TS/TSX)
├── tests/                   # unit и интеграционные тесты ядра
├── examples/jaffle-shop/    # демо-проект, копируется `init --example jaffle-shop`
├── docker/Dockerfile        # образ: сборка web → сборка ядра с плагинами → runtime
├── scripts/                 # generate_jaffle_seeds.py — генератор демо-данных
├── docs/                    # документация, ADR, план
├── .github/workflows/       # ci.yml (ruff, mypy, web lint/typecheck/vitest, unit ×3 ОС × 2 Python, e2e Playwright), integration.yml (Docker-интеграция, вручную), docs.yml (сайт на Pages), docker.yml (образ в GHCR), release.yml + release-please.yml + publish-pypi.yml (релиз, PyPI, GHCR)
├── pyproject.toml, uv.lock  # ядро, extras с плагинами, настройки ruff/mypy/pytest
├── AGENTS.md, CLAUDE.md     # инструкции для агентов-разработчиков
└── README.md, LICENSE (MIT)
```

Каждый плагин устроен одинаково: `pyproject.toml` с entry point в группе
`platybus.plugins`, код в `src/platybus_<имя>/`, тесты в `tests/`.

## 5. Ядро `src/platybus/` по модулям

Направление зависимостей: `config` → `storage` → `catalog` → `connectors` → `engine` →
`plugins` → `etl` → `scheduler` → `server` / `cli`. `cli` и `server` — тонкие адаптеры без
бизнес-логики. Ядро никогда не импортирует пакет плагина; плагины импортируют ядро.

### 5.1 Общие модули верхнего уровня

| Файл | Назначение |
|---|---|
| `errors.py` | Иерархия ошибок `PlatybusError`: у каждой код, HTTP-статус и код выхода CLI |
| `log.py` | Настройка structlog: консоль или JSON (`PLATYBUS_LOG_FORMAT=json`), уровень из `PLATYBUS_LOG_LEVEL` |
| `sqlutil.py` | Экранирование SQL: `quote_ident`, `quote_qualified`, `quote_literal`, `split_qualified` |
| `scaffold.py` | Создание проекта для `platybus init`: шаблон ядра плюс файлы движка моделей по умолчанию (например `dbt_project.yml`) либо готовый пример |
| `client.py` | Единый клиент для CLI: `LocalClient` (движок в процессе) и `RemoteClient` (HTTP API сервера) |

### 5.2 `config/` — конфигурация

| Файл | Назначение |
|---|---|
| `project.py` | Модель `platybus.yml`: `name`, `server` (host, port, token, allowed_hosts), `storage.url`, `catalog.url`/`name`, `engine`, `scheduler`, `plugins` (transform, dashboards, settings), `vars` |
| `connections.py` | Модель `connections.yml`: имя → URL или `{url, description}`. Ссылки `${ENV}` раскрываются только при использовании |
| `pipelines.py` | Спецификация пайплайна: seeds, extract, transform, checks, schedule |
| `env.py` | Подстановка `${VAR}`, `${VAR:-default}`, `$${VAR}`; чтение и запись `.env`; подстановка в URL с кодированием логина, пароля и параметров |
| `secrets.py` | `mask()` скрывает пароли и токены в URL, DSN и текстах ошибок; `redact()` вырезает известные значения |
| `loader.py` | Поиск `platybus.yml`, загрузка проекта, слияние с `plugins.yml`, понятные ошибки YAML и валидации |
| `runtime.py` | Определение режима и адресов хранилища и каталога |
| `schema.py` | Экспорт JSON Schema (`platybus`, `connections`, `pipeline` плюс модели плагинов) |

Значения по умолчанию: порт `8765`, хост `127.0.0.1`, пул из 4 соединений, таймаут запроса
60 с, лимит 10 000 строк, планировщик включён, часовой пояс UTC, имя каталога `lake`.

### 5.3 `storage/` — объектное хранилище

Протокол `ObjectStore` (`put`, `get`, `exists`, `delete`, `list`, `ensure`, `location`) и
две реализации: `LocalStore` (папка на диске) и `S3Store` (через `obstore`). Раскладка:
`lake/` (Parquet-файлы DuckLake), `staging/`, `exports/`.

### 5.4 `catalog/` — табличный формат

- `base.py` — протокол `TableFormat` и тип `Snapshot`; формат спрятан за интерфейсом,
  чтобы позже добавить Iceberg.
- `ducklake.py` — `DuckLakeFormat`: расширения DuckDB, доступ к S3, подключение каталога
  (SQLite или Postgres) с `DATA_PATH` в хранилище. Inlining мелких вставок отключён —
  данные всегда ложатся Parquet-ом. Создаёт схемы `raw`, `staging`, `marts`, `platybus_meta`.
- `meta.py` — служебные таблицы `platybus_meta.runs` и `platybus_meta.watermarks`.

### 5.5 `connectors/` — контракт подключений

Самих коннекторов в ядре нет. Здесь лежит то, что нужно плагинам-коннекторам:

- `base.py` — контракт `Connector` (`test`, `attach`, `source_sql`, `read`, `list_objects`),
  `ParsedUrl`, `ReadRequest`, `CursorFilter`, `ConnectionCheck`, `ConnectorDependencyError`.
- `registry.py` — реестр «схема URL → класс», наполняется плагинами.
- `common.py`, `database.py`, `files.py` — общие заготовки для коннекторов к базам и файлам.
- `refs.py` — определяет, какие подключения упомянуты в SQL (для ленивого подключения).
- `manage.py` — управление `connections.yml`: добавление и удаление построчно с
  сохранением комментариев, список, проверка доступности, просмотр объектов.

### 5.6 `engine/` — движок DuckDB

- `core.py` — `Engine`: один экземпляр DuckDB, пул соединений, для каждого запроса таймаут,
  лимит строк и отмена по `query_id`; режим «только чтение» (разрешён только `SELECT`);
  ленивое подключение источников, упомянутых в SQL.
- `result.py`, `serialize.py` — результат как таблица Arrow; вывод в JSON, CSV, Parquet.
- `introspect.py` — обзор каталога: схемы, таблицы и представления, колонки.

### 5.7 `plugins/` — плагинная система

| Файл | Назначение |
|---|---|
| `base.py` | `Plugin` (что вносит плагин), `ConnectorSpec` и `FormField` (описание формы подключения для UI) |
| `transform.py` | Контракт движка моделей: `TransformEngine`, `TransformProject` (список и выбор моделей, план шагов запуска), `ModelInfo`; заглушка `NoTransform` |
| `dashboards.py` | Контракт провайдера дашбордов: `DashboardProvider` (режим `native` или `webview`), `DashboardEntry` |
| `webview.py` | Общая база для webview-провайдеров: настройки, кэш списка, запросы к API инструмента |
| `registry.py` | Поиск плагинов по entry points, выбор активного движка и провайдеров; сломанный плагин не роняет платформу |
| `forms.py` | Сборка URL подключения из значений формы |
| `manage.py` | Список плагинов с их состоянием, сохранение выбора и настроек в `plugins.yml`, перенос секретов в `.env`, создание подключения из формы |

Выбор плагинов: секция `plugins:` в `platybus.yml`; изменения из UI и `platybus plugins use`
пишутся в `plugins.yml`, который её перекрывает. Движок моделей: значение из YAML →
переменная `PLATYBUS_TRANSFORM` → dbt, если установлен → иначе установленный.

### 5.8 `etl/` — пайплайны

Порядок выполнения: **seeds → extract → модели (плагин) → проверки**.

| Файл | Назначение |
|---|---|
| `specs.py` | Поиск и загрузка `pipelines/*.yml` |
| `seeds.py` | CSV из `seeds/` → таблицы `raw.<имя>` |
| `extract.py` | Загрузка из коннекторов в таблицы озера в одном из четырёх режимов, повторы при сбоях |
| `watermarks.py` | Отметки инкремента в `platybus_meta.watermarks` |
| `checks.py` | Проверки качества: `not_null`, `unique`, `accepted_values`, произвольный SQL; серьёзность `error` или `warn` |
| `runner.py` | Запуск пайплайна: шаги ядра плюс план шагов от движка моделей, пошаговая статистика, блокировка «один запуск на пайплайн» |
| `history.py` | История запусков в `platybus_meta.runs` и состояние текущих запусков |
| `service.py` | Представления пайплайнов, запусков и моделей для API и CLI |

Режимы загрузки (`mode`): `full` — таблица пересоздаётся; `append` — строки дописываются;
`incremental` — берутся строки с `cursor` больше сохранённой отметки, при заданном `key` —
upsert; `merge` — `MERGE INTO` по ключу.

### 5.9 `scheduler/`, `server/`, `deploy/`, `cli/`

- **`scheduler/service.py`** — cron-расписания пайплайнов (APScheduler) и пул рабочих
  потоков для запусков через API. Зависшие после сбоя запуски помечаются упавшими.
- **`server/`** — FastAPI: `app.py` (единый формат ошибок, Bearer-токен, проверка `Host`,
  раздача UI, подключение роутеров плагинов), `providers.py` (провайдеры дашбордов и
  перечитывание проекта после изменений из UI), `routers/`, `schemas/`.
- **`deploy/`** — `state.py` (файл `server.json`, проверка здоровья), `lite.py` (сервер
  фоновым процессом), `full.py` (docker compose: `seaweedfs`, `seaweedfs-init`, `postgres`,
  `platybus`; генерация учётных данных, ожидание готовности, статус, логи).
- **`cli/`** — команды, см. раздел 8.

### 5.10 `hub/`, `stores/`, `sandbox/`, `datasets.py`

- **`hub/`** — `Hub` (файл `platybus-hub.yml`, каталог `projects/`, внешние проекты,
  режим одного проекта), `create_project` / `remove_project`, метаданные проекта
  (title, description, labels); `service.py` — «Создать проект» целиком (хранилище,
  движок, источники, набор данных) с откатом при ошибке.
- **`stores/`** — контракт хранилища (`StoreBackend`, `BaseStore.attach_sql()`,
  `StoreCapabilities`, `StoreSpec`, пресеты песочницы), встроенные `ducklake` и `duckdb`,
  реестр типов, управление `stores.yml` (секреты уходят в `.env`). Служебные таблицы
  (`platybus_meta.runs`, `.watermarks`) живут в основном DuckLake или в приватном
  `platybus_system`, если основное хранилище другое.
- **`sandbox/`** — описание сервисов (`SandboxService`), реестр (встроенные + плагины),
  генерация docker compose (порты только на 127.0.0.1, healthcheck, init-контейнеры),
  запуск в фоне, статус, логи. Состояние — `~/.platybus/sandbox` (`PLATYBUS_SANDBOX_DIR`).
- **`datasets.py`** — контракт наборов данных (`DatasetSpec`, опции через Pydantic) и
  загрузка через store-aware `create_table_as`.
- **`templates/default/`** — шаблон проекта для `platybus init`.

## 6. Плагины `plugins/`

### 6.1 Коннекторы

| Плагин | Схемы URL | Как работает |
|---|---|---|
| `postgres` | `postgres://`, `postgresql://` | DuckDB подключает базу только на чтение под именем подключения; запросы и фильтр инкремента выполняются на стороне источника. В `platybus sql` таблицы доступны как `<подключение>.<схема>.<таблица>` |
| `clickhouse` | `clickhouse://`, `clickhouses://` | Клиент `clickhouse-connect` по HTTP, данные идут потоком Arrow. Источник для extract-шагов; как каталог в `platybus sql` не доступен |
| `mysql` | `mysql://`, `mariadb://` | Как Postgres, через расширение DuckDB |
| `sqlite` | `sqlite:///путь` | Локальный файл SQLite, типы колонок сохраняются |
| `files` | `s3://`, `gs://`, `gcs://`, `http(s)://`, `file://` | CSV, Parquet, JSON из объектных хранилищ, по ссылке и с диска |

Каждый коннектор описывает поля формы (`FormField`) — по ним UI строит диалог добавления.

### 6.2 Движки моделей

| Плагин | Что делает |
|---|---|
| `dbt` (по умолчанию) | Корень проекта — это dbt-проект. `platybus run` запускает один `dbt build` на выбранные модели в отдельном процессе-воркере; каждый шаг пайплайна ждёт результат своей модели. Тесты dbt становятся шагами-проверками. Профиль с подключением к озеру генерируется в `.platybus/dbt/`, секреты на диск не пишутся. Подробно: [plugins/dbt.md](plugins/dbt.md) |
| `sql` | Прежний встроенный движок: модели `models/<схема>/<имя>.sql` с `ref()`, `source()`, `config()`, `var()`, `is_incremental()`; материализации `view`, `table`, `incremental`. Без лишних зависимостей и без задержки на старт. Подробно: [models.md](models.md) |

Одни и те же файлы моделей работают под обоими движками; переключение —
`platybus plugins use --transform sql` или на странице Plugins.

### 6.3 Провайдеры дашбордов

| Плагин | Режим | Что делает |
|---|---|---|
| `native` | native | Дашборды из `dashboards/*.yml`: привязка параметров, кэш результатов по номеру снапшота, API `/api/dashboards`. Виджеты: `kpi`, `line`, `bar`, `area`, `pie`, `table`, `markdown` |
| `superset` | webview | Список дашбордов из API Superset (если заданы логин и пароль) либо заданный вручную; показ во фрейме |
| `redash` | webview | Список из API Redash по ключу; во фрейм встраиваются только опубликованные дашборды |

Настройка webview — `plugins.settings.<имя>` (минимум `url`) или форма на странице Plugins.
Что нужно разрешить на стороне Superset и Redash: [plugins/webview-dashboards.md](plugins/webview-dashboards.md).

### 6.4 Хранилища

| Плагин / тип | Вид | Возможности | Движки |
|---|---|---|---|
| `ducklake` (ядро) | lakehouse | всё, включая снапшоты | `sql`, `dbt` |
| `duckdb` (ядро) | warehouse | всё, кроме снапшотов; один процесс-писатель | `sql` |
| `iceberg` | lakehouse, REST-каталог | нет views; атомарная пересборка одним коммитом каталога (pyiceberg), MERGE и снапшоты есть | `sql`, `dbt` |
| `postgres` | warehouse | нет views и снапшотов | `sql`, `dbt` |

Подробно: [stores/README.md](stores/README.md), [stores/iceberg.md](stores/iceberg.md),
[stores/postgres.md](stores/postgres.md).

### 6.5 Песочница и наборы данных

| Сервис | Порт на 127.0.0.1 | Кто даёт |
|---|---|---|
| `s3` (SeaweedFS) | 18333 | ядро |
| `postgres` (базы `warehouse` и `shop` с данными) | 15432 | ядро |
| `clickhouse` (таблица `events`) | 18123 | плагин `clickhouse` |
| `iceberg` (REST-каталог) | 18181 | плагин `iceberg` |

Наборы данных плагина `samples`: `tpch` (масштаб 0.01 / 0.1 / 1), `jaffle_shop`,
`web_events`, `taxi_trips`. Подробно: [sandbox.md](sandbox.md), [datasets.md](datasets.md).

### 6.6 ИИ-ассистент, скиллы, MCP

Модуль `src/platybus/assistant/`: инструменты (каталог, read-only SQL с серверной
проверкой типа запроса, логи запусков и сервера с маскировкой секретов, пайплайны,
дашборды с записью только при `allow_dashboard_writes`, скиллы), цикл агента со стримингом,
беседы в `.platybus/assistant/`, MCP-сервер. Провайдеры — плагин `assistant` (Anthropic,
OpenAI-совместимый, Ollama), встроенные скиллы — плагин `skills`. UI: страницы Assistant и
Skills в проекте, Settings → Assistant (провайдер, MCP), хаб-страница Marketplace.
Подробно: [assistant.md](assistant.md), [skills.md](skills.md), [mcp.md](mcp.md).

## 7. HTTP API

Хаб: `GET /api/hub`, `GET`/`POST /api/projects`, `GET`/`PATCH`/`DELETE /api/projects/{id}`,
`GET /api/services` (каталог типов хранилищ, движков, коннекторов, наборов данных),
`GET /api/datasets`, `GET /api/sandbox`, `POST /api/sandbox:start`, `POST /api/sandbox:stop`,
`GET /api/sandbox/logs`. Всё ниже относится к проекту и доступно под
`/api/projects/{id}/…` (без префикса — для проекта по умолчанию); добавлены также
`stores` (список, добавление, `:test`, `:set-default`, удаление), `files` (редактор файлов
проекта) и `datasets/{name}:load`.

| Метод и путь | Что делает |
|---|---|
| `GET /api/health` | Состояние, версия, режим, тип каталога, адрес хранилища |
| `POST /api/sql` | Выполнить SQL; `?format=json\|csv\|parquet` |
| `POST /api/queries/{id}:cancel` | Отменить выполняющийся запрос |
| `GET /api/catalog/schemas`, `/tables`, `/tables/{schema}/{table}`, `/snapshots` | Обзор каталога и снапшоты |
| `GET /api/pipelines`, `GET /api/pipelines/{name}` | Пайплайны (включая активный движок моделей) |
| `POST /api/pipelines/{name}:run` | Поставить запуск в очередь (ответ 202) |
| `GET /api/runs`, `GET /api/runs/{run_id}` | История запусков, шаги и лог |
| `GET /api/models`, `GET /api/models/{schema}/{name}` | Модели, исходный и скомпилированный SQL |
| `GET /api/connectors` | Установленные коннекторы и поля их форм |
| `GET /api/connections`, `GET /api/connections/{name}` | Подключения (URL замаскированы) |
| `POST /api/connections` | Создать подключение из формы или по URL; секреты уходят в `.env` |
| `DELETE /api/connections/{name}` | Удалить подключение |
| `POST /api/connections/{name}:test` | Проверка доступности |
| `GET /api/connections/{name}/objects` | Таблицы или объекты источника |
| `GET /api/plugins` | Плагины, их состояние и схема настроек |
| `PUT /api/plugins/{name}/settings` | Сохранить настройки плагина |
| `GET`/`PUT /api/plugin-selection` | Активный движок моделей и провайдеры дашбордов |
| `GET /api/dashboard-providers`, `/{name}/dashboards` | Провайдеры и их дашборды |
| `GET /api/dashboards…` (плагин `native`) | Спецификации, данные виджетов, варианты фильтров |

Интерактивная документация: `/api/docs`. Ошибки приходят в виде `{"error": {"code", "message"}}`.

## 8. Команды CLI

| Команда | Что делает |
|---|---|
| `platybus init [DIR] [--example NAME] [--force]` | Создать проект из шаблона или примера |
| `platybus up [--lite] [-d] [--port] [--build] [--image]` | Запустить платформу |
| `platybus down [--volumes]` | Остановить (с `--volumes` — удалить данные full-режима) |
| `platybus status`, `platybus logs`, `platybus open` | Состояние, логи, открыть UI |
| `platybus sql [QUERY] [-f FILE] [-o table\|json\|csv]` | Выполнить SQL |
| `platybus run PIPELINE [--select] [--full-refresh]` | Запустить пайплайн; код выхода 2 при сбое |
| `platybus runs [list]`, `platybus runs show RUN_ID` | История запусков |
| `platybus pipelines`, `platybus compile MODEL` | Список пайплайнов; скомпилированный SQL модели |
| `platybus connect add\|list\|test\|rm` | Управление подключениями |
| `platybus plugins`, `platybus plugins use` | Установленные плагины; выбор движка и провайдеров |
| `platybus hub init\|info`, `platybus projects [create\|delete]` | Хаб и его проекты; глобальный флаг `--project/-P` |
| `platybus stores [types\|add\|test\|rm]` | Хранилища проекта |
| `platybus sandbox up\|down\|status\|logs` | Тестовые контейнеры |
| `platybus datasets [load NAME]` | Тестовые наборы данных |
| `platybus assistant ask\|config` | Вопрос ассистенту из терминала, настройка провайдера |
| `platybus skills [list\|marketplace\|install\|remove\|enable\|disable]` | Скиллы ассистента |
| `platybus mcp [--project]` | MCP-сервер по stdio |
| `platybus dev schema`, `platybus dev openapi` | Экспорт JSON Schema и OpenAPI |

Коды выхода: 0 — успех, 1 — ошибка пользователя или конфигурации, 2 — сбой выполнения.

## 9. Проект пользователя

```
my-lake/
├── platybus.yml          # настройки: сервер, хранилище, каталог, движок, расписание, плагины, vars
├── plugins.yml           # выбор и настройки плагинов, сделанные из UI (перекрывает platybus.yml)
├── connections.yml       # подключения по URL, секреты через ${ENV}
├── .env                  # значения секретов (в .gitignore); сюда же пишет UI
├── dbt_project.yml       # для движка dbt (вместе с macros/ и models/sources.yml)
├── pipelines/*.yml       # seeds + extract + transform + checks + schedule
├── models/<схема>/*.sql  # модели
├── dashboards/*.yml      # нативные дашборды
├── seeds/*.csv           # CSV, загружаемые как таблицы raw.<имя>
└── .platybus/            # локальное состояние (в .gitignore): данные, каталог, логи, server.json
```

## 10. Веб-интерфейс `web/`

Сборка: Vite 6, React 19, TypeScript, TanStack Query, react-router, Monaco (встроен в
бандл), ECharts. Результат `npm run build` попадает в wheel.

Консоль устроена как в Google Cloud: верхняя панель с выбором проекта, страницы хаба и
страницы проекта по «плоскостям». Подробно: [ui.md](ui.md).

| Страница | Что умеет |
|---|---|
| Projects (`/`) | Список проектов с хранилищем, движком, статусом и метками; поиск; удаление с вводом id |
| Create project (`/new`) | Мастер: Basics → Store (карточки lakehouse / warehouse с возможностями, форма из `settings_schema`, «Use sandbox») → Transform (несовместимые движки недоступны с причиной) → Ingestion (источники, набор данных) → Review → результат проверок |
| Overview | Хранилища, источники, ingestion-задачи, модели, последние запуски, быстрые действия |
| Ingestion | Sources (подключения, пресеты песочницы) и Ingestion jobs: источник → таблицы → режим full / append / incremental / merge → расписание → `PUT /pipelines/{name}` → «Run now» |
| Transform | Модели с исходным и скомпилированным SQL, редактор Monaco, запуск выбранных моделей, Runs с шагами и логами |
| Store | Хранилища (тип, основное, статус, возможности; добавить, проверить, сделать основным, удалить) и Catalog с выбором хранилища, снапшоты и «Query this version» |
| SQL, Dashboards | SQL-редактор (черновик и история на проект), дашборды проекта |
| Sample data, Files, Settings | Загрузка наборов данных; дерево файлов проекта с редактором; название, метки, плагины, удаление |
| Sandbox, Services | Запуск и остановка тестовых контейнеров, их статус и логи; каталог сервисов |

Режим одного проекта (`platybus up` в каталоге проекта): без выбора проекта и без создания.

Интерфейс плотный: основной текст 12,5 px, элементы управления 26 px, все размеры заданы
токенами в `web/src/styles/tokens.css`. Светлая и тёмная темы; на сенсорных экранах
элементы крупнее.

## 11. Тесты, сборка, безопасность

| Набор | Объём |
|---|---|
| Unit ядра и плагинов (`tests/unit/`, `plugins/*/tests/`) | около 880 тестов |
| Интеграционные (Docker, testcontainers): Postgres, MySQL, ClickHouse, SeaweedFS, озеро на S3 с каталогом в Postgres, `jaffle_pg`, полный режим, хранилища Iceberg и PostgreSQL, dbt на PostgreSQL и Iceberg, Apache Polaris (OAuth2), песочница с изоляцией проектов | около 75 тестов |
| Фронтенд (Vitest) | 111 тестов |
| E2E (Playwright, настоящий хаб) | 6 сценариев |

Команды: `uv run ruff check . && uv run ruff format --check .`,
`uv run mypy src plugins/*/src`, `uv run pytest -m "not integration"`,
`uv run pytest -m integration`, `cd web && npm run lint && npm run typecheck && npm test`.

Сборка: `uv build` (в wheel входят шаблон, пример, шаблон compose и собранный UI);
`docker/Dockerfile` собирает образ с набором плагинов из аргумента `PLATYBUS_EXTRA`
(по умолчанию `all`).

Безопасность:

- Секреты задаются через `${ENV}` или `.env`; в логах, API и выводе CLI маскируются.
  Секреты из форм UI пишутся только в `.env`, в YAML попадает ссылка `${VAR}`.
- Без `server.token` API отвечает только на `localhost` и хосты из `server.allowed_hosts`
  (защита от DNS rebinding); с токеном — по Bearer-авторизации.
- Запросы дашбордов выполняются только на чтение (разрешён только `SELECT`), значения
  фильтров передаются параметрами.
- Идентификаторы из конфигов проверяются и экранируются; Jinja в моделях `sql`-движка
  работает в песочнице.

## 12. Известные ограничения и открытые дефекты

| Серьёзность | Проблема |
|---|---|
| Средняя | Пароль каталога Postgres виден в пути ATTACH через `duckdb_databases()` |
| Низкая | Iceberg: нет views (DuckDB их не читает); каталоги с SigV4 пересобирают таблицы неатомарно |
| Низкая | Iceberg-песочница: REST fixture держит один общий реестр namespace, проекты делят каталог |
| Низкая | dbt на PostgreSQL: типы, которых нет в Postgres, нужно кастовать в модели |

Прочее:

- **dbt**: холодный старт около 10 с из-за импорта dbt (движок `sql` — около 1,5 с). В
  lite-режиме dbt работает в один поток: параллельная запись в SQLite-каталог даёт
  `database is locked`. dbt работает с основными хранилищами PostgreSQL и Iceberg (проверено
  интеграционными тестами); на хранилище `duckdb` — только движок `sql`. Сгенерированный `profiles.yml` не содержит параметров подключения, поэтому
  для ручного запуска dbt CLI не подходит.
- **Iceberg**: проверен с `apache/iceberg-rest-fixture` и Apache Polaris (OAuth2); AWS Glue,
  SigV4 и выдача учётных данных каталогом не проверены. В каталоге нет числа строк.
- **Superset и Redash**: встраивание проверено на тестовой странице, не на живых
  экземплярах; оба инструмента по умолчанию ограничивают показ во фрейме.
- **ClickHouse**: только HTTP-интерфейс и только чтение; в `platybus sql` недоступен.
- Релиз ещё не опубликован (пакеты на PyPI, образ в GHCR): workflow готовы, шаги — в
  [releasing.md](releasing.md). До публикации на чистой машине `platybus up` требует `--build`.
- Вычисления выполняются на одной машине — осознанное ограничение DuckDB.
- Ролей и прав доступа нет (запланировано в M8).
