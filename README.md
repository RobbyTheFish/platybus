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

> **Status: `0.1.0`, release prepared.** Milestones M0–M6.6 of the [roadmap](docs/PLAN.md)
> are done and M7 is ready in the repository (docs site, benchmark, release workflows); the
> packages are not on PyPI yet, so install from source for now.

<p align="center">
  <img src="docs/assets/demo.gif" alt="Creating a project, running SQL and browsing the catalog in the Platybus UI" width="820">
</p>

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
- **AI assistant** — a chat in every project (and a side panel, Ctrl/Cmd+I) that browses the
  catalog, runs read-only SQL, reads run and server logs and builds native dashboards. Works
  with Anthropic, any OpenAI-compatible API (OpenAI, OpenRouter, vLLM, LM Studio) and Ollama.
  See [docs/assistant.md](docs/assistant.md).
- **Skills marketplace** — instruction packs for the assistant (SQL analyst, dashboard
  builder, data quality, pipeline debugging, dbt modeling) installed per project, plus your
  own or a remote index. See [docs/skills.md](docs/skills.md).
- **MCP server** — the same tools for Claude Desktop, Cursor and other MCP clients:
  `platybus mcp` (stdio) or `/mcp/<project>` on the running server. See [docs/mcp.md](docs/mcp.md).
- **Modular** — stores, connectors, transform engines, dashboard providers, datasets and
  sandbox services are plugins discovered through entry points.

## Stores

| Type | Kind | Plugin | Views | Atomic replace | MERGE | Snapshots | Engines |
|---|---|---|---|---|---|---|---|
| `ducklake` | lakehouse (Parquet + SQLite/Postgres catalog) | core | ✅ | ✅ | ✅ | ✅ | sql, dbt |
| `duckdb` | warehouse (one local file) | core | ✅ | ✅ | ✅ | — | sql |
| `iceberg` | lakehouse (REST catalog + S3) | `platybus-iceberg` | — | ✅¹ | ✅ | ✅ | sql, dbt |
| `postgres` | warehouse | `platybus-postgres` | — | ✅ | ✅ | — | sql, dbt |

¹ One atomic catalog commit that keeps the table's history (through pyiceberg); not with
SigV4-signed catalogs, and not for dbt `table` models. See [docs/stores/iceberg.md](docs/stores/iceberg.md).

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
| `platybus-assistant` | assistant providers: Anthropic, OpenAI-compatible, Ollama |
| `platybus-skills` | bundled assistant skills |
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
uv run pytest -m integration               # needs Docker (testcontainers)
cd web && npm ci && npm run lint && npm run typecheck && npm test
cd web && npm run build && npm run e2e     # Playwright tests against a real hub
cd web && npm run dev                      # UI dev server, proxies /api to :8765
uv run --only-group docs mkdocs serve      # documentation site
uv run python scripts/benchmark.py --scale 0.1   # TPC-H benchmark (docs/benchmark.md)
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
| 🟡 | **M7** First release | docs site, benchmark, `v0.1.0` on PyPI and an image on GHCR — everything is in the repo; publishing is the last step ([docs/releasing.md](docs/releasing.md)) |
| ✅ | **M8.1** AI assistant, skills, MCP | a question in the chat runs SQL, reads logs and saves a dashboard; the same tools work over MCP |
| ⬜ | **M8** Stretch goals | see below |

## TODO

**M7 — release**

- [x] Documentation site (mkdocs-material, deployed to GitHub Pages by `docs.yml`): quickstart, guides for stores and connectors.
- [x] Demo GIF; CI, docs, PyPI, Python and license badges.
- [x] Benchmark: TPC-H SF1 and SF0.1 through the `tpch` dataset with resource usage — [docs/benchmark.md](docs/benchmark.md).
- [x] CHANGELOG, release-please, release workflow (PyPI Trusted Publishing, GHCR image) — [docs/releasing.md](docs/releasing.md).
- [ ] Publish `v0.1.0`: PyPI trusted publishers, Pages and the `pypi` environment in the repository settings, then the first tag.
- [ ] Coverage badge (needs a coverage service).

**Known gaps (closed)**

- [x] Iceberg: atomic table rebuilds in one catalog commit, keeping the snapshot history.
- [x] Iceberg: dbt verified and enabled; OAuth2 verified against Apache Polaris.
- [x] PostgreSQL store: HUGEINT kept exact as `numeric(38,0)`; ENUM, STRUCT, MAP and UNION columns stored.
- [x] Sandbox: every project gets its own DuckLake (catalog schema and S3 prefix) and its own Postgres warehouse database.
- [x] UI: create-project draft survives reloads (secrets are never stored); unsaved file edits guarded on in-app navigation; accessible names.
- [x] Postgres connection errors name host, port and database.
- [x] A changed connection URL is re-attached at once; removed connections are detached.
- [x] Playwright end-to-end tests for the main UI flows (`npm run e2e`, `e2e` CI job).

**Known gaps (open)**

- [ ] Iceberg views: DuckDB cannot read Iceberg views, so `view` models stay tables.
- [ ] Iceberg: AWS Glue / SigV4 and credential vending are unverified; SigV4 catalogs fall back to non-atomic rebuilds.
- [ ] Iceberg sandbox: the REST fixture has one shared namespace registry, so sandbox projects share the Iceberg catalog.
- [ ] dbt on PostgreSQL: types Postgres cannot hold must be cast in the model (the ETL cast layer does not apply to tables dbt creates).
- [ ] Integration tests in CI are a placeholder (run on demand); make them run on every push.

**M8 — stretch goals**

- [x] MCP server (`platybus mcp`): catalog, read-only SQL, logs and dashboards for LLM agents.
- [x] AI assistant chat with Anthropic / OpenAI-compatible / Ollama providers; skills marketplace.
- [ ] Assistant: verify the providers against the live Anthropic, OpenAI and Ollama APIs (adapters are tested against mocked streams).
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
| AI assistant, skills, MCP | [docs/assistant.md](docs/assistant.md), [docs/skills.md](docs/skills.md), [docs/mcp.md](docs/mcp.md) |
| CLI reference | [docs/cli.md](docs/cli.md) |
| Deployment | [docs/deployment.md](docs/deployment.md) |
| Benchmark | [docs/benchmark.md](docs/benchmark.md) |
| Releasing | [docs/releasing.md](docs/releasing.md) |

## License

[MIT](LICENSE)
