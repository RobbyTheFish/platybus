<p align="center">
  <img src="assets/logo.png" alt="Platybus" width="420">
</p>

<p align="center">
  <a href="https://github.com/RobbyTheFish/platybus/actions/workflows/ci.yml"><img src="https://github.com/RobbyTheFish/platybus/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://robbythefish.github.io/platybus/"><img src="https://github.com/RobbyTheFish/platybus/actions/workflows/docs.yml/badge.svg" alt="Docs"></a>
  <a href="https://pypi.org/project/platybus/"><img src="https://img.shields.io/pypi/v/platybus" alt="PyPI version"></a>
  <a href="https://pypi.org/project/platybus/"><img src="https://img.shields.io/pypi/pyversions/platybus" alt="Python versions"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
</p>

<p align="center">
  <b>A hub for small data platforms.</b><br>
  Create a project, pick where its tables live, connect sources, build models —
  from a cloud-console-style UI, the CLI or plain YAML.
</p>

> **Status: pre-release (`0.1.0.dev0`).** Milestones M0–M6.6 of the [roadmap](docs/PLAN.md)
> are done; the next one is the first public release (M7). Install from source for now.

---

## Contents

- [What it is](#what-it-is)
- [Quick start](#quick-start)
- [Features](#features)
- [Stores](#stores)
- [Plugins](#plugins)
- [Architecture](#architecture)
- [Development](#development)
- [Roadmap and checkpoints](#roadmap-and-checkpoints)
- [TODO](#todo)
- [Documentation](#documentation)

## What it is

Standing up even a small analytics stack usually means wiring object storage, a warehouse,
an orchestrator, dbt and a BI tool together. Platybus packs that into one process with a small
core and everything optional as a plugin.

One Platybus server is a **hub** of **projects**. Each project is a data platform of its own,
built from three kinds of services — the same idea as a Google Cloud project:

| Service | What it does | Options |
|---|---|---|
| **Store** | Where the tables live. Every store is attached to DuckDB as a catalog, so one project can have several and query across them | DuckLake (default, zero config), DuckDB file, Apache Iceberg (REST catalog), PostgreSQL |
| **Ingestion** | Sources by URL and ingestion jobs: `full`, `append`, `incremental` (cursor) or `merge` (key), on a cron schedule | PostgreSQL, MySQL, SQLite, ClickHouse, S3, GCS, HTTP and local files |
| **Transform** | Models, data quality checks, run history | dbt (default) or a lightweight dbt-style SQL engine |

Around them: a SQL editor, a catalog browser with snapshots and time travel, dashboards as
code, a **sandbox** of local test containers and ready-made **sample datasets**.

Everything a project is made of is a file you can keep in git: `platybus.yml`, `stores.yml`,
`connections.yml`, `pipelines/*.yml`, `models/**/*.sql`, `dashboards/*.yml`. Secrets live only
in `.env` and are masked in logs, the API and the UI.

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/), Node.js ≥ 20.18 (to build the UI), Docker only
for the sandbox and the integration tests.

```bash
git clone https://github.com/RobbyTheFish/platybus.git && cd platybus
uv sync --all-packages --all-extras          # core + every plugin in plugins/
cd web && npm ci && npm run build && cd ..   # web UI, bundled into the Python package
```

### 1. Start a hub

```bash
uv run platybus hub init .tmp/myhub
cd .tmp/myhub
uv run platybus up -d                        # http://127.0.0.1:8765
```

Open <http://127.0.0.1:8765> and click **Create project**. The wizard goes
**Basics → Store → Transform → Ingestion → Review**: for a first try pick the *Demo pipeline*
template, the DuckLake store, the dbt engine and the *Jaffle shop* sample dataset. Then run the
`demo` pipeline and look at the result in **Catalog** and the **SQL editor**.

The same from the CLI:

```bash
uv run platybus projects create shop
uv run platybus -P shop datasets load jaffle_shop
uv run platybus -P shop sql "select count(*) from jaffle_shop.orders"
```

### 2. Try Iceberg or PostgreSQL with the sandbox

```bash
uv run platybus sandbox up        # S3, Postgres, ClickHouse, Iceberg REST catalog (first start pulls images)
uv run platybus sandbox status
```

In the wizard choose **Apache Iceberg** or **PostgreSQL** and click **Use sandbox**; the store
settings are filled in for the local containers. The sandbox Postgres also has a `shop`
database with source data for ingestion jobs. Details: [docs/sandbox.md](docs/sandbox.md).

### 3. Stop

```bash
uv run platybus down
uv run platybus sandbox down      # --volumes also deletes the sandbox data
```

### A single project without a hub

```bash
uv run platybus init .tmp/demo --example jaffle-shop && cd .tmp/demo
uv run platybus up --lite -d      # no Docker: local files + SQLite catalog
uv run platybus run jaffle        # seeds -> models -> checks
uv run platybus sql "select * from marts.orders_daily order by day desc limit 7"
```

`platybus up` without `--lite` runs the project with Docker Compose (SeaweedFS + Postgres +
Platybus): see [docs/deployment.md](docs/deployment.md).

## Features

- **Hub of projects** — create, list, rename, label and delete projects in the UI, the CLI
  (`platybus projects`) or the API (`/api/projects`); every project resource lives under
  `/api/projects/{id}/…`. See [docs/hub.md](docs/hub.md).
- **Stores on demand** — DuckLake, DuckDB, [Apache Iceberg](docs/stores/iceberg.md) and
  [PostgreSQL](docs/stores/postgres.md); several stores per project and queries across them
  (`lake.raw.orders join wh.public.customers`). See [Stores](#stores).
- **Connect anything by URL** — `postgres://`, `mysql://`, `sqlite:///`, `clickhouse://`,
  `s3://`, `gs://`, `https://…csv|parquet`, `file://`.
- **ETL as code** — YAML pipelines with seeds, extracts in four load modes, models, checks and
  cron schedules; incremental watermarks are committed right after each extract.
- **Models with dbt or plain SQL** — [dbt](docs/plugins/dbt.md) runs in a persistent worker
  process against the project's stores (DuckLake and PostgreSQL), passwords never touch the
  disk; the `sql` engine starts instantly and needs no dbt.
- **Dashboards as code** — YAML + SQL rendered with ECharts, or existing Superset / Redash
  embedded as [web views](docs/plugins/webview-dashboards.md).
- **Sandbox** — local S3, Postgres (with seeded source data), ClickHouse and Iceberg REST
  containers with one command, bound to `127.0.0.1` only.
- **Sample datasets** — `tpch` (scale 0.01 / 0.1 / 1), `jaffle_shop`, `web_events`,
  `taxi_trips`, loadable into any store. See [docs/datasets.md](docs/datasets.md).
- **Cloud-console UI** — project picker, create-project wizard, per-project Overview,
  Ingestion, Transform, Store, SQL, Dashboards, Sample data, Files and Settings pages; compact,
  light and dark, down to phone width. See [docs/ui.md](docs/ui.md).
- **Modular** — stores, connectors, transform engines, dashboard providers, datasets and
  sandbox services are plugins discovered through entry points.

## Stores

| Type | Kind | Plugin | Views | Atomic replace | MERGE | Snapshots | Engines |
|---|---|---|---|---|---|---|---|
| `ducklake` | lakehouse (Parquet + SQLite/Postgres catalog) | core | ✅ | ✅ | ✅ | ✅ | sql, dbt |
| `duckdb` | warehouse (one local file) | core | ✅ | ✅ | ✅ | — | sql |
| `iceberg` | lakehouse (REST catalog + S3) | `platybus-iceberg` | — | — | ✅ | ✅ | sql |
| `postgres` | warehouse | `platybus-postgres` | — | ✅ | ✅ | — | sql, dbt |

Pipelines and models adapt to what a store lacks: a `view` model becomes a table (the run
log says so), MERGE falls back to DELETE + INSERT in one transaction. Configuration is
`stores.yml` in the project:

```yaml
default: lake
stores:
  lake:
    type: ducklake
  wh:
    type: postgres
    host: db.internal
    database: dwh
    user: dwh
    password: ${WH_PASSWORD}   # the value is in .env
```

More: [docs/stores/README.md](docs/stores/README.md).

## Plugins

| Plugin | Provides |
|---|---|
| `platybus-dbt` | dbt transform engine (default) |
| `platybus-sqlmodels` | built-in-style SQL transform engine |
| `platybus-iceberg` | Apache Iceberg store, Iceberg REST sandbox service |
| `platybus-postgres` | PostgreSQL connector and warehouse store |
| `platybus-clickhouse` | ClickHouse connector and sandbox service |
| `platybus-mysql`, `platybus-sqlite`, `platybus-files` | MySQL, SQLite, S3/GCS/HTTP/local file connectors |
| `platybus-samples` | sample datasets |
| `platybus-dashboards` | native YAML dashboards |
| `platybus-superset`, `platybus-redash` | web-view dashboards |

Extras: `platybus[standard]` (dbt, native dashboards, Postgres, files, samples) and
`platybus[all]`. Writing a plugin: [docs/plugins/README.md](docs/plugins/README.md).

## Architecture

```
            web UI (React) ── CLI (Typer)
                     │            │
                     ▼            ▼
   hub ── FastAPI server: /api/projects/{id}/… · scheduler · sandbox runner
                     │
         ┌───────────┼──────────────────────────────┐
         ▼           ▼                              ▼
   connectors ─▶ ETL runner ─▶ transform plugin (dbt | sql)
   (plugins)         │
                     ▼
              DuckDB engine ── attaches every store of the project as a catalog
                     │
     ┌───────────┬───┴──────────┬──────────────┐
     ▼           ▼              ▼              ▼
  DuckLake    DuckDB file    Iceberg REST    PostgreSQL
  (S3/local)                 (+ S3)
```

Module boundaries: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · decisions:
[docs/adr/](docs/adr/) · full map of the code (in Russian):
[docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md).

## Development

```bash
uv sync --all-packages --all-extras
uv run ruff check . && uv run ruff format --check .
uv run mypy src plugins/*/src
uv run pytest -m "not integration"         # ~850 unit tests, no Docker
uv run pytest -m integration               # ~60 tests, needs Docker (testcontainers)
cd web && npm ci && npm run lint && npm run typecheck && npm test
cd web && npm run dev                      # UI dev server, proxies /api to :8765
```

Conventions (Conventional Commits, ADRs, secrets handling, tests for every fix) are in
[AGENTS.md](AGENTS.md).

## Roadmap and checkpoints

Each milestone ends with a checkpoint that must hold before the next one starts. Full plan
(in Russian): [docs/PLAN.md](docs/PLAN.md).

| | Milestone | Checkpoint |
|---|---|---|
| ✅ | **M0** Foundation: skeleton, CLI, config models, CI | `platybus --help`, lint, types and tests green on Linux, macOS, Windows |
| ✅ | **M1** Object store + DuckLake catalog | `platybus sql` writes and reads lake tables with snapshots |
| ✅ | **M2** Engine + HTTP API | SQL, catalog and query cancel over `/api` |
| ✅ | **M3** Connectors by URL | Postgres, MySQL, SQLite, S3, GCS, HTTP and files readable from SQL |
| ✅ | **M4** ETL | jaffle-shop runs end to end: seeds, four load modes, models, checks, schedules |
| ✅ | **M5** Web UI + dashboards | catalog, SQL editor, pipelines and dashboards in the browser |
| ✅ | **M6** One-command deployment | `platybus up` brings up S3 + Postgres + Platybus with Docker |
| ✅ | **M6.5** Plugin architecture, UI configuration | sources, transform engine and dashboard providers chosen without touching the core |
| ✅ | **M6.6** Hub, stores, sandbox | a project on Iceberg or PostgreSQL created from the UI with sandbox data, ingestion and models run, results visible in catalog and SQL |
| ⬜ | **M7** First release | docs site, benchmark, `v0.1.0` on PyPI and an image on GHCR |
| ⬜ | **M8** Stretch goals | see below |

## TODO

**M7 — release**

- [ ] Documentation site (mkdocs-material on GitHub Pages): quickstart, guides for stores and connectors.
- [ ] Demo GIF in this README; CI, coverage, PyPI and license badges.
- [ ] Benchmark: TPC-H SF1 through the `tpch` dataset, resource usage section.
- [ ] `v0.1.0` on PyPI, CHANGELOG, release automation; Docker image on GHCR so `platybus up` works without `--build`.

**Known gaps**

- [ ] Iceberg: atomic table rebuilds (today DROP + RENAME, which also restarts the snapshot history); views; dbt.
- [ ] Iceberg: verify Polaris and AWS Glue with OAuth2 / SigV4 against live catalogs (only the generated SQL is tested).
- [ ] PostgreSQL store: HUGEINT is stored as `double precision`; STRUCT and ENUM columns are not supported.
- [ ] Sandbox: projects using the sandbox DuckLake preset share one lake; give each project its own catalog database and S3 prefix.
- [ ] UI: keep the create-project wizard on reload; guard unsaved file edits on in-app navigation; accessible names for top-bar links and table checkboxes.
- [ ] Show host and port in Postgres source check errors.
- [ ] A changed connection URL may stay bound to the old database until the server restarts.
- [ ] Playwright end-to-end tests for the main UI flows.

**M8 — stretch goals**

- [ ] MCP server (`platybus mcp`): catalog and read-only SQL for LLM agents.
- [ ] Authentication with tokens and read-only roles.
- [ ] Column-level lineage graph of models in the UI.
- [ ] Postgres wire protocol or Arrow Flight SQL for external BI tools.
- [ ] Python steps in pipelines, `dlt` integration for SaaS sources.
- [ ] Helm chart for Kubernetes.

## Documentation

| Topic | Where |
|---|---|
| Hub and projects | [docs/hub.md](docs/hub.md) |
| Stores, Iceberg, PostgreSQL | [docs/stores/](docs/stores/README.md) |
| Sandbox and sample data | [docs/sandbox.md](docs/sandbox.md), [docs/datasets.md](docs/datasets.md) |
| Pipelines, models, dashboards | [docs/pipelines.md](docs/pipelines.md), [docs/models.md](docs/models.md), [docs/dashboards.md](docs/dashboards.md) |
| Connectors | [docs/connectors/](docs/connectors/) |
| Plugins, dbt, web-view dashboards | [docs/plugins/](docs/plugins/README.md) |
| Web UI | [docs/ui.md](docs/ui.md) |
| CLI reference | [docs/cli.md](docs/cli.md) |
| Deployment | [docs/deployment.md](docs/deployment.md) |

## License

[MIT](LICENSE)
