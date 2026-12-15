# Platybus — concept and project plan

> A compact all-in-one data platform: S3 object storage, analytical relational tables
> (a lakehouse), ETL and dashboards. Deployed with one command; external storage is
> connected by URL.

---

## 1. Idea and positioning

**Problem.** Even a learning stack "data → marts → charts" means assembling a zoo:
MinIO + Postgres/ClickHouse + Airflow + dbt + Superset. That is dozens of containers,
gigabytes of RAM and a day of setup.

**Solution.** Platybus is one Python package and one CLI that run a minimal but real
lakehouse:

| Layer | What it does | Built on |
|---|---|---|
| **Storage** | S3-compatible object storage (built in or external) | SeaweedFS (full) / local FS (lite), accessed through `obstore`/`fsspec` |
| **Tables** | Relational analytical tables with ACID, time travel and schemas | DuckDB + **DuckLake** (Parquet data on S3, catalog in Postgres/SQLite) |
| **ETL** | Extracts from sources + dbt-style SQL models + schedules | Own declarative engine on YAML/SQL/Jinja, APScheduler |
| **Dashboards** | Dashboards as code (YAML + SQL) and a SQL editor in the UI | FastAPI + React/Vite + Apache ECharts |
| **Connectors** | External sources and storage connected by URL | `scheme://` → connector registry; DuckDB extensions `postgres`, `mysql`, `sqlite`, `httpfs` |

**Metaphor.** A platypus looks assembled from different animals, like a platform assembled
from different layers. The tail is the data bus that packets run along.

**Target user:** an analyst or engineer who needs a working lakehouse locally or on one VM
in 5 minutes; a student; a team building a prototype.

**Non-goals (explicitly):** distributed compute (Spark/Trino), multi-tenant SaaS, replacing
Airflow for hundreds of DAGs, petabytes.

---

## 2. User experience — "like dbt / Airflow"

```bash
uv tool install platybus          # or pipx install platybus
platybus init my-lake             # project scaffold
cd my-lake
platybus up                       # full: docker compose (SeaweedFS + Postgres catalog + server)
platybus up --lite                # lite: no Docker, one process, local FS + SQLite catalog

platybus connect add shop "postgres://analyst:${PG_PASS}@db.local:5432/shop"
platybus connect add ext  "s3://partner-bucket/exports?endpoint=https://s3.example.com&region=eu-1"
platybus connect test shop

platybus run orders               # run a pipeline
platybus sql "select * from marts.sales_daily limit 10"
platybus open                     # open the UI (http://localhost:8765)
platybus down
```

### A user's project (created by `init`)

```
my-lake/
├── platybus.yml          # project settings: mode, ports, storage, catalog
├── connections.yml       # connections by URL, ${ENV_VAR} supported
├── pipelines/
│   └── orders.yml        # extract + transform + schedule
├── models/
│   ├── staging/stg_orders.sql
│   └── marts/sales_daily.sql
├── dashboards/
│   └── sales.yml
├── seeds/                # CSV files loaded as tables
└── .platybus/            # local state (gitignored): lite data, logs, runs
```

### Pipeline example

```yaml
# pipelines/orders.yml
name: orders
schedule: "0 * * * *"            # cron; optional
extract:
  - from: shop                   # connection name from connections.yml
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

### Model example

```sql
-- models/marts/sales_daily.sql
{{ config(materialized='table') }}
select date_trunc('day', o.created_at) as day,
       sum(o.amount * fx.rate)         as revenue
from {{ ref('stg_orders') }} o
join {{ source('raw', 'fx_rates') }} fx using (currency)
group by 1
```

### Dashboard example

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

## 3. Architecture (short)

In detail: [ARCHITECTURE.md](ARCHITECTURE.md); the current code: [code-map.md](code-map.md).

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

Key decisions (recorded in `docs/adr/`):

1. **DuckDB + DuckLake** as the engine and table format. Data is Parquet in S3, metadata
   in a SQL database. This gives ACID, snapshots, time travel and *several processes
   working at once* (unlike a single `.duckdb` file). The format sits behind the
   `TableFormat` interface so Iceberg can be added.
2. **SeaweedFS** as the built-in S3 in full mode (Apache-2.0, light, one binary). MinIO
   was not chosen because of AGPL and because its community edition went into
   maintenance mode without ready builds. Any external S3 connects by URL.
3. **Two deployment modes** with the same API: `lite` (one process, zero dependencies —
   for demos, tests, a laptop) and `full` (docker compose — production-like).
4. **Everything as code**: connections, pipelines, models, dashboards are YAML/SQL in git.
   The UI reads and (optionally) writes the same files.
5. **Connectors by URL scheme**: `postgres://`, `mysql://`, `sqlite:///`, `s3://`, `gs://`,
   `https://…csv|parquet|json`, `file://`. Adding a connector = one module + registering
   the scheme.

---

## 4. Tech stack

| Area | Choice | Why |
|---|---|---|
| Language | Python 3.12+ | data ecosystem, DuckDB, fast start |
| Packaging / build | `uv`, `hatchling` | speed, lock file, `uv tool install` |
| CLI | Typer + Rich | generated help, nice output |
| Config | Pydantic v2 + PyYAML, `${ENV}` interpolation | validation and JSON Schema for IDEs |
| Engine | DuckDB (+ `ducklake`, `httpfs`, `postgres`, `mysql`, `sqlite`) | embedded OLAP |
| SQL templates | Jinja2 + sqlglot (dependency parsing, lint) | dbt-like experience |
| Scheduler | APScheduler 3 | embedded cron |
| API | FastAPI + uvicorn, OpenAPI → TS client | type-safe frontend |
| Web UI | React 19 + Vite + TypeScript, TanStack Query, Monaco, ECharts | SQL editor and charts |
| Storage | SeaweedFS (full), local FS (lite), `obstore` | S3 API |
| Catalog | Postgres 16 (full), SQLite (lite) | DuckLake metadata |
| Logs | structlog (JSON in full mode) | |
| Quality | ruff, mypy (strict), pytest, testcontainers, Playwright (e2e), eslint | |
| CI/CD | GitHub Actions, PyPI trusted publishing, GHCR image | |
| Docs | mkdocs-material on GitHub Pages | |

---

## 5. Repository layout (as planned)

The current layout, with plugins, is in [code-map.md](code-map.md).

```
platybus/
├── src/platybus/
│   ├── cli/            # Typer app: init, up, down, connect, run, sql, open, status
│   ├── config/         # Pydantic models of platybus.yml, connections.yml, pipelines, dashboards
│   ├── storage/        # ObjectStore: local | s3 (obstore), bucket management
│   ├── catalog/        # DuckLake: attach, schemas, snapshots, TableFormat interface
│   ├── engine/         # DuckDB session pool, limits, query cancel, Arrow results
│   ├── connectors/     # base.py, registry.py, postgres.py, mysql.py, sqlite.py, s3.py, http.py, file.py
│   ├── etl/            # specs, runner, load modes, watermarks, model DAG, checks
│   ├── scheduler/      # schedules, run history (platybus_meta.runs table)
│   ├── dashboards/     # dashboard specs, parameter binding, result cache
│   ├── server/         # FastAPI: routers/, schemas/, serving the built web/
│   ├── deploy/         # lite supervisor, docker compose generation, health checks
│   └── templates/      # scaffold for `platybus init`
├── web/                # React UI
├── tests/{unit,integration,e2e}/
├── examples/jaffle-shop/   # demo project with data
├── docker/             # Dockerfile, compose.yml.j2
├── docs/               # PLAN, ARCHITECTURE, adr/, user documentation
└── assets/             # logo
```

---

## 6. Roadmap (milestones)

> Agents tick `[x]` for finished items in the same commit that finishes them.

Estimates are for one developer working on a side project (~10–15 h/week). Every
milestone ends with green CI and an updated README.

### M0. Foundation (1 week)
- [x] `pyproject.toml` (uv, hatchling), `src/` layout, ruff/mypy/pytest, pre-commit.
- [x] GitHub Actions: lint → typecheck → unit tests (Linux/macOS/Windows).
- [x] Typer skeleton: `platybus --version`, `platybus init` (copies the template).
- [x] Pydantic models of `platybus.yml` / `connections.yml`, `${ENV}` interpolation, JSON Schema (`platybus dev schema`).
- [x] Base contracts: `platybus.errors` (`PlatybusError` and subclasses), `platybus.config.secrets.mask()`, structlog logging.
- **Done when:** `uv tool install .` → `platybus init demo` creates a valid project.

### M1. Storage and catalog (1–2 weeks)
- [x] `ObjectStore` interface, `LocalStore` and `S3Store` implementations.
- [x] DuckLake: attaching the catalog (SQLite/Postgres) with `DATA_PATH` on the store.
- [x] `platybus sql "..."` in lite mode: create table / insert / select / time travel.
- [x] `platybus_meta` schema: internal tables (runs, watermarks).
- **Done when:** in lite mode a table is created, its data lies as Parquet in `.platybus/data`, and `AT (VERSION => n)` works.

### M2. Engine and API (1–2 weeks)
- [x] DuckDB connection pool, timeouts, row limit, cancel, Arrow results → JSON/CSV/Parquet.
- [x] FastAPI: `/api/sql`, `/api/catalog` (schemas/tables/columns/snapshots), `/api/health`.
- [x] `platybus up --lite` starts the server; `platybus dev openapi` → `web/src/api` (openapi-typescript).
- **Done when:** `curl -X POST /api/sql` returns data; the catalog can be browsed through the API.

### M3. Connectors by URL (2 weeks)
- [x] `Connector` protocol: `test()`, `list_objects()`, `read(query|path) -> RecordBatchReader`, `attach(duckdb)`.
- [x] Scheme registry, `ParsedUrl` (query parameters → options), `ConnectorDependencyError`, secrets masked in logs.
- [x] Implementations: `postgres`, `mysql`, `sqlite`, `s3`/`gs` (httpfs + secrets), `https` (csv/parquet/json), `file`.
- [x] `platybus connect add|list|test|rm`.
- [x] Integration tests with testcontainers (Postgres, MySQL, SeaweedFS).
- **Done when:** external Postgres and S3 connect with one line and are readable through `platybus sql`.

### M4. ETL (2–3 weeks)
- [x] Pipeline specs; `full | append | incremental | merge` modes (MERGE INTO in DuckLake).
- [x] Watermarks for increments, idempotency, retries.
- [x] Models: Jinja (`ref`, `source`, `config`, `var`), DAG from `ref`, topological sort, `select` syntax (`staging.*`, `+model`).
- [x] `view | table | incremental` materializations. Seeds from CSV.
- [x] Checks: `not_null`, `unique`, `accepted_values`, custom SQL.
- [x] Scheduler + run history + logs; `platybus run`, `platybus runs`.
- [x] Demo project `examples/jaffle-shop` and `platybus init --example jaffle-shop`.
- **Done when:** the jaffle-shop demo pipeline loads data from Postgres incrementally and builds marts on a schedule.
  _Verified:_ `jaffle` runs on a schedule under `up --lite`; the incremental load from Postgres (`pipelines/jaffle_pg.yml`) is covered by the integration test `tests/integration/etl/test_jaffle_pg.py` (delta + upsert + watermark).

### M5. Web UI and dashboards (2–3 weeks)
- [x] Layout: Catalog · SQL editor (Monaco, catalog autocompletion) · Pipelines/runs · Dashboards.
- [x] Dashboards rendered from YAML: `kpi`, `line`, `bar`, `area`, `pie`, `table`, `markdown`; filters; cache.
- [x] Light/dark theme, Platybus branding.
- [x] The web build is embedded in the wheel (`server` serves the static files).
- **Done when:** `platybus up --lite && platybus open` shows the demo dashboard with live data.

### M6. One-command deployment (1–2 weeks)
- [x] Dockerfile (multi-stage: web build → python slim), image on GHCR.
- [x] `platybus up` renders `compose.yml` from a template: `seaweedfs`, `postgres` (catalog), `platybus` (server + scheduler); health checks, volumes, automatic bucket creation.
- [x] `platybus status | logs | down [--volumes]`.
- **Done when:** on a clean machine with Docker, `uv tool install platybus && platybus init x && cd x && platybus up` → a working UI in < 2 min.

### M6.5. Plugin architecture and configuration from the UI
> Added after the MVP: the core must stay light, flexible and modular ([ADR 0004](adr/0004-plugin-architecture.md)).
- [x] Plugin contracts and discovery through the `platybus.plugins` entry points; a `plugins:` section in `platybus.yml`, `plugins.yml` for choices made in the UI; `platybus plugins`.
- [x] Connectors moved into plugins: `postgres`, `mysql`, `sqlite`, `files` (S3, GCS, HTTP, local); a new `clickhouse` plugin.
- [x] Transform engines as plugins: `dbt` (default) and `sql` (the former built-in model engine).
- [x] Dashboards as plugins: `native` (YAML + ECharts), webview `superset` and `redash`.
- [x] UI: adding and removing sources through plugin-provided forms, a Plugins page (engine, providers, settings), dashboard provider tabs, a denser interface.
- [x] Secrets from the UI are saved to `.env`; the token-less API answers only localhost and `server.allowed_hosts`.
- **Done when:** a source is connected from the UI, and the transform engine and dashboard provider are chosen without touching the core.

### M6.6. Hub of projects, stores on demand, sandbox
> The first version of Platybus as a hub of data platforms in the spirit of Google Cloud ([ADR 0005](adr/0005-hub-projects-stores.md)).
- [x] Hub of projects: `platybus hub init`, "Create project" (CLI, `POST /api/projects`, a UI wizard) with a store, transform engine, sources and a dataset; the project API under `/api/projects/{id}/…`, the service catalog `/api/services`.
- [x] Stores as plugins (`stores.yml`, several stores per project, cross-store queries): DuckLake, DuckDB, native Apache Iceberg (REST catalog), PostgreSQL as a warehouse; store capabilities (`replace_table`, `views`, `merge`, `snapshots`) respected by pipelines and models.
- [x] dbt on DuckLake, PostgreSQL and Iceberg; generated dbt profiles contain no connection details.
- [x] Sandbox: test containers for S3, Postgres (a `shop` database with data), ClickHouse, Iceberg REST — `platybus sandbox`, `/api/sandbox`, "Use sandbox" presets in forms.
- [x] Sample datasets (`samples` plugin): `tpch`, `jaffle_shop`, `web_events`, `taxi_trips`.
- [x] Hub web console: project list, creation wizard, project pages Overview / Ingestion / Transform / Store / SQL / Dashboards / Sample data / Files / Settings, Sandbox and Services pages.
- **Done when:** a project on Iceberg or Postgres with sandbox data is created from the UI, an ingestion job and models run, and the result is visible in the catalog and SQL.

### M7. Portfolio polish (1–2 weeks)
- [x] Documentation with mkdocs-material and the `docs.yml` build workflow (`mkdocs.yml`), quickstart, and guides for stores and connectors; Pages deployment is tracked separately below.
- [x] Demo GIF in the README, badges (CI, docs, PyPI, Python, license); a coverage badge once there is a coverage service.
- [x] TPC-H SF1 and SF0.1 benchmark (`scripts/benchmark.py`, [benchmark.md](benchmark.md)): load 26.7 s, 22 queries 3.05 s, peak memory 1.7 GB.
- [x] CHANGELOG, release-please, release workflow: PyPI through API-token publishing or manual Trusted Publishing recovery, and an image on GHCR ([releasing.md](releasing.md)).
- [x] `v0.1.0` released on GitHub: tag, GitHub Release with the packages, image on GHCR.
- [ ] Finish M7 publishing: all 16 packages have `0.1.1` on PyPI, but only `platybus`, `platybus-assistant`, `platybus-clickhouse` and `platybus-dashboards` have a `0.1.0` release there; the other 12 packages have no `0.1.0` release. The `v0.1.0` package set is therefore incomplete, and the documentation site still needs to be deployed on GitHub Pages.
- [x] Known gaps after M6.6 closed: atomic rebuilds and dbt on Iceberg, Polaris (OAuth2) verified, PostgreSQL types, project isolation in the sandbox, re-attach on URL change, wizard draft and unsaved-edit guards in the UI, Playwright e2e tests.
- **Done when:** `pip install platybus` installs the release from PyPI, the docs site opens, the image pulls from GHCR.

### M8.1. AI assistant, skills and MCP
> [ADR 0006](adr/0006-assistant-skills-mcp.md).
- [x] Assistant chat in a project and a side panel: catalog, read-only SQL, run and server logs, creating dashboards (when the project allows it).
- [x] Provider plugins: Anthropic, OpenAI-compatible (OpenAI, OpenRouter, vLLM, LM Studio), Ollama; keys come from the environment or `.env`, and UI-entered keys are saved to `.env`.
- [x] Skills (`skills/<name>/SKILL.md`) and a marketplace: the bundled set from the `skills` plugin and a remote index.
- [x] MCP server: `platybus mcp` (stdio) and `/mcp/{project}` (Streamable HTTP) with the same tools.
- [ ] Verify the providers against the live APIs (now tested against mocked streams and a mock server).
- **Done when:** a question in the chat leads to a SQL query and a saved dashboard, and the same tools are available from Claude Desktop or Cursor over MCP.

### M8.2. Snowflake and Databricks connectors
> Design: [design/warehouse-connectors.md](design/warehouse-connectors.md).
- [ ] `platybus-snowflake`: extracts from Snowflake (key-pair, PAT or OAuth auth), queries run in Snowflake and stream back as Arrow, cursor pushdown with bound parameters, upper-case names folded to lower case.
- [ ] `platybus-databricks`: extracts from a Databricks SQL warehouse (PAT or OAuth M2M), Arrow / Cloud Fetch results, Unity Catalog three-part names.
- [ ] Connection test and source browsing never start warehouse compute; a `platybus` query tag for cost tracking.
- [ ] Tests on fake drivers in CI, live tests on real accounts run by hand; `docs/connectors/snowflake.md` and `databricks.md`.
- **Done when:** an incremental ingestion job from each service, configured from the UI, loads data into a DuckLake project and a second run picks up only new rows.

### M8.3. Apache Spark connector
> Design: [design/spark-connector.md](design/spark-connector.md).
- [x] `platybus-spark`: extracts from a Spark cluster through Spark Connect (`sc://`), queries run in Spark, Arrow results, cursor pushdown with parameterized SQL.
- [x] Large results: Arrow batches are streamed from the server into a connection-local DuckDB temp table before the target write, avoiding a whole-result client-side `toArrow()`; end-to-end memory is not bounded by one batch.
- [x] Sandbox service `spark` (Spark Connect server with a `demo.orders` table) and integration tests against it.
- [x] `docs/connectors/spark.md`.
- [ ] Reading the sandbox Iceberg catalog from Spark (needs the Iceberg runtime and S3 jars in the image).
- **Done when:** an incremental ingestion job from the sandbox Spark, configured from the UI, loads a table into a DuckLake project, and a second run picks up only new rows.

### M8.4. BI tools in the sandbox
- [x] On-demand sandbox services: not started by `platybus sandbox up` / Start all, started and stopped by name (CLI, API, Sandbox page).
- [x] Superset and Redash in the sandbox, set up with an admin and the sample `shop` data; **Use sandbox** in their plugin settings.
- **Done when:** a Superset or Redash dashboard on sandbox data shows in the Dashboards tab of a project, with both tools started from the UI.

### M8. Stretch goals (optional)
- ~~**MCP server** `platybus mcp`~~ — done in M8.1.
- Basic authentication (tokens) and read-only roles.
- A lineage graph of models in the UI (from the DAG + sqlglot column-level lineage).
- ~~Iceberg as a second `TableFormat`~~ — done in M6.6 (`iceberg` plugin).
- Postgres wire protocol or Arrow Flight SQL for external BI (Metabase, Superset).
- Python steps in pipelines, `dlt` integration for SaaS sources.
- A Helm chart for Kubernetes.

**MVP total (M0–M6): ~11–16 weeks.**

---

## 7. Quality and engineering practices

- Test pyramid: unit (no network or Docker) → integration (testcontainers, `integration` marker) → e2e (Playwright against a real hub).
- Coverage ≥ 80% for `config`, `connectors`, `etl`.
- mypy strict, ruff (including the `S` security rules), no secrets in logs.
- An ADR for every architectural decision (`docs/adr/NNNN-*.md`).
- Conventional Commits, one feature per branch/PR, an automatic CHANGELOG.

---

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| DuckLake is young, its API changes | `TableFormat` interface, pinned DuckDB version, integration tests on the catalog |
| DuckDB is one machine | A deliberate scope; document the limits; M8 — external engines through connectors |
| Windows/macOS differences (paths, Docker) | CI matrix on 3 OSes for unit tests, `pathlib` everywhere |
| Scope creep | Strict "Done when" for every milestone; stretch goals only after v0.1.0 |
| Secrets in `connections.yml` | Only `${ENV}`, `.env` in `.gitignore`, masking in logs and the API |

---

## 9. What the project shows in a portfolio

- Designing a multi-layer system with clear interfaces.
- A modern data stack: lakehouse, Parquet, DuckDB, S3, incremental ETL.
- Product thinking: one-command DX, everything as code, documentation.
- Fullstack: Python API + React UI, Docker, CI/CD, package publishing.
