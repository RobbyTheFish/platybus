<p align="center">
  <img src="assets/logo.png" alt="Platybus" width="420">
</p>

<p align="center">
  <a href="https://github.com/RobbyTheFish/platybus/actions/workflows/ci.yml"><img src="https://github.com/RobbyTheFish/platybus/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/RobbyTheFish/platybus/actions/workflows/docs.yml"><img src="https://github.com/RobbyTheFish/platybus/actions/workflows/docs.yml/badge.svg" alt="Docs"></a>
  <a href="https://pypi.org/project/platybus/"><img src="https://img.shields.io/pypi/v/platybus" alt="PyPI version"></a>
  <a href="https://pypi.org/project/platybus/"><img src="https://img.shields.io/pypi/pyversions/platybus" alt="Python versions"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
</p>

<p align="center">
  <b>A hub for small data platforms.</b><br>
  Create a project, pick where its tables live, connect sources, build models —
  from a cloud-console-style UI, the CLI or plain YAML.
</p>

> **`v0.1.1`.** Install it from PyPI, run it with one command, keep everything
> it builds in git. See the [CHANGELOG](CHANGELOG.md) for what is in it.

<p align="center">
  <img src="docs/assets/demo.gif" alt="Creating a project, running SQL and browsing the catalog in the Platybus UI" width="820">
</p>

---

## Contents

- [What it is](#what-it-is)
- [Install](#install)
- [Quick start](#quick-start)
- [Features](#features)
- [Stores](#stores)
- [Plugins](#plugins)
- [Architecture](#architecture)
- [Development](#development)
- [Roadmap](#roadmap)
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
| **Ingestion** | Sources by URL and ingestion jobs: `full`, `append`, `incremental` (cursor) or `merge` (key), on a cron schedule | PostgreSQL, MySQL, SQLite, ClickHouse, Apache Spark, S3, GCS, HTTP and local files |
| **Transform** | Models, data quality checks, run history | dbt (default) or a lightweight dbt-style SQL engine |

Around them: a SQL editor, a catalog browser with snapshots and time travel, dashboards as
code, a **sandbox** of local test containers and ready-made **sample datasets**.

Everything a project is made of is a file you can keep in git: `platybus.yml`, `stores.yml`,
`connections.yml`, `pipelines/*.yml`, `models/**/*.sql`, `dashboards/*.yml`. Secrets come from
environment variables or `.env` and are masked in logs, the API and the UI; secrets entered in
the UI are written to `.env`.

## Install

```bash
pip install "platybus[standard]"         # or: uv tool install "platybus[standard]"
platybus --version
```

Python 3.12+. The `standard` extra brings what a new project expects: dbt, native dashboards,
PostgreSQL, file sources, sample datasets and the AI assistant; `platybus[all]` installs every
plugin, and single plugins are extras too (`platybus[iceberg]`, `platybus[clickhouse]`, …).
Docker is needed only for the sandbox and for `platybus up` in full mode, which runs the
image `ghcr.io/robbythefish/platybus`.

## Quick start

### 1. Start a hub

```bash
platybus hub init myhub && cd myhub
platybus up -d                               # http://127.0.0.1:8765
```

Open <http://127.0.0.1:8765> and click **Create project**. The wizard goes
**Basics → Store → Transform → Ingestion → Review**: for a first try pick the *Demo pipeline*
template, the DuckLake store, the dbt engine and the *Jaffle shop* sample dataset. Then run the
`demo` pipeline and look at the result in **Catalog** and the **SQL editor**.

The same from the CLI:

```bash
platybus projects create shop
platybus -P shop datasets load jaffle_shop
platybus -P shop sql "select count(*) from jaffle_shop.orders"
```

### 2. Ask the assistant

In a project open **Settings → Assistant**, choose a provider (Anthropic, an OpenAI-compatible
API or a local Ollama) and enter its API key (it is saved to the project's `.env`). Then ask in **Assistant** or in the side panel
(Ctrl/Cmd+I), for example *"which customers ordered most last month? make a dashboard"*: it looks up the
catalog, runs read-only SQL and saves a dashboard. Install more skills from **Marketplace**.
The same tools are available to Claude Desktop, Cursor and other MCP clients:

```bash
platybus mcp -P shop               # stdio; or http://127.0.0.1:8765/mcp/shop
```

### 3. Try Iceberg or PostgreSQL with the sandbox

```bash
platybus sandbox up        # S3, Postgres, ClickHouse, Spark, Iceberg REST catalog (first start pulls images)
platybus sandbox status
```

In the wizard choose **Apache Iceberg** or **PostgreSQL** and click **Use sandbox**; the store
settings are filled in for the local containers. The sandbox Postgres also has a `shop`
database with source data for ingestion jobs. Details: [docs/sandbox.md](docs/sandbox.md).

### 4. Stop

```bash
platybus down
platybus sandbox down      # --volumes also deletes the sandbox data
```

### A single project without a hub

```bash
platybus init demo --example jaffle-shop && cd demo
platybus up --lite -d      # no Docker: local files + SQLite catalog
platybus run jaffle        # seeds -> models -> checks
platybus sql "select * from marts.orders_daily order by day desc limit 7"
```

`platybus up` without `--lite` runs the project with Docker Compose (SeaweedFS + Postgres +
Platybus): see [docs/deployment.md](docs/deployment.md).

## Features

- **Hub of projects** — create, list and delete projects in the UI, the CLI
  (`platybus projects`) or the API (`/api/projects`); rename and label them in the UI or through
  `PATCH /api/projects/{id}`. Every project resource lives under `/api/projects/{id}/…`. See
  [docs/hub.md](docs/hub.md).
- **Stores on demand** — DuckLake, DuckDB, [Apache Iceberg](docs/stores/iceberg.md) and
  [PostgreSQL](docs/stores/postgres.md); several stores per project and queries across them
  (`lake.raw.orders join wh.public.customers`). See [Stores](#stores).
- **Connect anything by URL** — `postgres://`, `mysql://`, `sqlite:///`, `clickhouse://`,
  `sc://` (Apache Spark Connect),
  `s3://`, `gs://`, `https://…csv|parquet`, `file://`.
- **ETL as code** — YAML pipelines with seeds, extracts in four load modes, models, checks and
  cron schedules; incremental watermarks are committed right after each extract.
- **Models with dbt or plain SQL** — [dbt](docs/plugins/dbt.md) runs in a persistent worker
  process against supported stores (DuckLake, PostgreSQL and Iceberg), and credentials are not
  written to generated dbt files; the `sql` engine starts instantly and needs no dbt.
- **Dashboards as code** — YAML + SQL rendered with ECharts, or existing Superset / Redash
  embedded as [web views](docs/plugins/webview-dashboards.md).
- **Sandbox** — local S3, Postgres (with seeded source data), ClickHouse, Spark, Iceberg REST and,
  on demand, Superset and Redash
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
| `platybus-spark` | Apache Spark connector (Spark Connect) and sandbox service |
| `platybus-mysql`, `platybus-sqlite`, `platybus-files` | MySQL, SQLite, S3/GCS/HTTP/local file connectors |
| `platybus-samples` | sample datasets |
| `platybus-assistant` | assistant providers: Anthropic, OpenAI-compatible, Ollama |
| `platybus-skills` | bundled assistant skills |
| `platybus-dashboards` | native YAML dashboards |
| `platybus-superset`, `platybus-redash` | web-view dashboards |

Extras: `platybus[standard]` (dbt, native dashboards, Postgres, files, samples, the AI
assistant and bundled skills) and `platybus[all]`. Writing a plugin:
[docs/plugins/README.md](docs/plugins/README.md).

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
[docs/adr/](docs/adr/) · full map of the code:
[docs/code-map.md](docs/code-map.md).

## Development

From a checkout — [uv](https://docs.astral.sh/uv/), Node.js ≥ 20.18 for the UI:

```bash
git clone https://github.com/RobbyTheFish/platybus.git && cd platybus
uv sync --all-packages --all-extras          # core + every plugin in plugins/
cd web && npm ci && npm run build && cd ..   # web UI, bundled into the Python package
uv run platybus --version                    # in a checkout, prefix commands with `uv run`
```

Checks:

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy src plugins/*/src
uv run pytest -m "not integration and not e2e"  # 1,065 unit tests, no Docker
uv run pytest -m integration               # needs Docker (testcontainers)
npm --prefix web ci
npm --prefix web run lint
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web exec -- playwright install chromium  # once: browser for Playwright
npm --prefix web run build
npm --prefix web run e2e                   # Playwright tests against a real hub
uv run python scripts/benchmark.py --scale 0.1   # TPC-H benchmark (docs/benchmark.md)
```

For interactive development, run these long-lived servers in separate terminals:

```bash
npm --prefix web run dev                   # UI dev server, proxies /api to :8765
uv run --only-group docs mkdocs serve      # documentation site
```

Development architecture, architectural decisions, and the engineering roadmap are documented in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/adr/](docs/adr/), and [docs/PLAN.md](docs/PLAN.md).

## Roadmap

`v0.1.1` includes the M0–M6 platform, release engineering, and the M8.1 assistant, skills and
MCP implementation. The full plan and remaining checkpoints are in [docs/PLAN.md](docs/PLAN.md).

| | Milestone |
|---|---|
| ✅ | **M0–M6** Foundation, DuckLake lakehouse, engine and HTTP API, connectors by URL, ETL, web UI and dashboards, one-command deployment |
| ✅ | **M6.5–M6.6** Plugin architecture; hub of projects, Iceberg and PostgreSQL stores, sandbox, sample datasets |
| ◐ | **M7** First release, benchmark and GHCR image; all packages have `0.1.1` on PyPI, but the `v0.1.0` package set is incomplete and Pages deployment is pending |
| ◐ | **M8.1** AI assistant, skills marketplace and MCP server are implemented; live-provider verification is pending |
| ⬜ | **M8** Next — see below |

**Next**

- [ ] Snowflake and Databricks connectors for ingestion jobs — [design](docs/design/warehouse-connectors.md).
- [ ] Authentication with tokens and read-only roles.
- [ ] Column-level lineage graph of models in the UI.
- [ ] Postgres wire protocol or Arrow Flight SQL for external BI tools.
- [ ] Python steps in pipelines, `dlt` integration for SaaS sources.
- [ ] Helm chart for Kubernetes.

**Known limitations**

- Iceberg: DuckDB cannot read Iceberg views, so `view` models stay tables; AWS Glue / SigV4
  catalogs are unverified and fall back to non-atomic rebuilds; sandbox projects share one
  Iceberg catalog.
- dbt on PostgreSQL: types Postgres cannot hold must be cast in the model.
- Assistant providers are tested against mocked API streams; report issues with
  live APIs.
- The Docker integration tests run on demand (the *Integration tests* workflow); unit, web
  and e2e tests run on every push to `main` and on pull requests, except for docs-only changes
  excluded by the workflow's `paths-ignore` filters.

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
