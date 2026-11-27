<p align="center">
  <img src="assets/logo.png" alt="Platybus" width="420">
</p>

<p align="center">
  <b>A compact data platform in one command:</b> S3 object storage · lakehouse tables · ETL · dashboards.
</p>

> **Status:** MVP (milestones M0–M6) implemented with a plugin architecture, pre-release —
> install from source (`uv sync --all-packages --all-extras`); PyPI/GHCR releases come
> with M7. See the [roadmap](docs/PLAN.md).

## Why

Standing up even a small analytics stack usually means wiring MinIO, a warehouse,
Airflow, dbt and Superset together. Platybus packs the essentials into a small core that
starts like `dbt` or `airflow standalone`, and everything else — connectors, the model
engine, dashboards — is a [plugin](docs/plugins/README.md) you add only if you need it:

```bash
uv tool install "platybus[standard]"   # core + dbt, native dashboards, postgres, files, samples
platybus init my-lake && cd my-lake
platybus up --lite          # no Docker: local storage + SQLite catalog
# or
platybus up                 # docker compose: SeaweedFS (S3) + Postgres catalog + Platybus
platybus status             # services, URL (http://127.0.0.1:8765)
platybus down               # stop; --volumes also deletes the data
```

Deployment details (ports, volumes, credentials, external S3/Postgres):
[docs/deployment.md](docs/deployment.md).
Try the bundled demo (the classic dbt jaffle-shop):

```bash
platybus init shop --example jaffle-shop && cd shop
platybus run jaffle                                   # seeds -> staging views -> marts -> checks
platybus sql "select * from marts.orders_daily order by day desc limit 7"
platybus runs                                         # run history
```

Pipelines and models: [docs/pipelines.md](docs/pipelines.md), [docs/models.md](docs/models.md),
CLI: [docs/cli.md](docs/cli.md).

Models are built by **dbt** (`platybus-dbt`, in `platybus[standard]`): the project root is
a dbt project and `platybus run` drives `dbt build` on the lake — see
[docs/plugins/dbt.md](docs/plugins/dbt.md). Prefer zero start-up cost and no dbt?
`platybus plugins use --transform sql` switches the same models to the built-in style
SQL engine.

## Features

- **Built-in S3** — SeaweedFS in full mode, local FS in lite mode, or any external S3 by URL.
- **Relational analytical tables** — DuckDB + [DuckLake](https://ducklake.select): Parquet on S3, ACID, snapshots, time travel.
- **Pluggable stores** — keep tables in DuckLake, a DuckDB file, [Apache Iceberg](docs/stores/iceberg.md) through a REST catalog or a [PostgreSQL](docs/stores/postgres.md) warehouse (`stores.yml`, [docs/stores](docs/stores/README.md)); the same pipelines and models run on each.
- **Connect anything by URL** — `postgres://`, `mysql://`, `sqlite:///`, `s3://`, `gs://`, `https://…csv|parquet`.
- **ETL as code** — YAML pipelines (full / append / incremental / merge), models built by [dbt](docs/plugins/dbt.md) (default) or a lightweight dbt-style SQL engine, checks, cron schedules.
- **Dashboards as code** — YAML + SQL, rendered with ECharts; or your existing Superset / Redash as [web views](docs/plugins/webview-dashboards.md); SQL editor and catalog browser in the web UI.
- **Sandbox and sample data** — `platybus sandbox up` starts local S3, Postgres and ClickHouse containers that stores and connectors can point at with one switch ([docs/sandbox.md](docs/sandbox.md)); `platybus datasets load tpch` fills a project with TPC-H, jaffle shop, web events or taxi trips ([docs/datasets.md](docs/datasets.md)).
- **Modular** — connectors, transform engines and dashboard providers are plugins, picked per project (`platybus plugins`, or the Plugins page). See [docs/plugins](docs/plugins/README.md).

```yaml
# connections.yml
shop: postgres://analyst:${PG_PASSWORD}@db.local:5432/shop
partner: s3://partner-bucket/exports?endpoint=https://s3.example.com&region=eu-1
```

## Web UI

`platybus up` serves a cloud-console-style UI at <http://localhost:8765> (guide:
[docs/ui.md](docs/ui.md)). The hub home lists **projects**; **Create project** is a wizard
(basics → store → transform engine → sources and sample data → review). Inside a project
(`/p/<id>/…`) the left navigation follows the planes: **Ingestion** (sources, ingestion jobs
built by picking tables and load modes), **Transform** (models with raw and compiled SQL,
engine switch, pipelines, runs with steps and logs), **Store** (stores with capabilities,
catalog with snapshots and "query this version"), then the **SQL editor**, **Dashboards**
(YAML + SQL, filters, auto-refresh), **Sample data**, **Files** (the project as code in a
Monaco editor) and **Settings**. Hub pages: **Sandbox** (local test containers) and
**Services** (what is installed). `platybus up --lite` inside a project directory serves just
that project. Compact, in light and dark themes, down to phone width.

```yaml
# dashboards/sales.yml
title: Sales
refresh: 5m
filters:
  - { name: period, type: daterange, default: last_30_days }
widgets:
  - { type: kpi, title: Revenue, format: currency,
      sql: "select sum(revenue) from marts.sales_daily where day between :period_from and :period_to" }
  - { type: line, title: Daily revenue, x: day, y: revenue,
      sql: "select day, revenue from marts.sales_daily where day between :period_from and :period_to order by day" }
```

Widget types: `kpi`, `line`, `bar`, `area`, `pie`, `table`, `markdown` — see
[docs/dashboards.md](docs/dashboards.md). UI development: `cd web && npm ci && npm run dev`
(Vite proxies `/api` to a running server; set `PLATYBUS_API` to change the target);
`npm run build` writes the bundle into `src/platybus/server/static/`, which the wheel ships.
```bash
platybus connect add shop 'postgres://analyst:${PG_PASSWORD}@db.local:5432/shop'
platybus sql "select count(*) from shop.public.orders"
```

| Connector | URL | Docs |
|---|---|---|
| PostgreSQL | `postgres://user:${PG_PASSWORD}@host:5432/db` | [postgres](docs/connectors/postgres.md) |
| MySQL / MariaDB | `mysql://user:${MYSQL_PASSWORD}@host:3306/db` | [mysql](docs/connectors/mysql.md) |
| SQLite | `sqlite:///data/app.sqlite` | [sqlite](docs/connectors/sqlite.md) |
| ClickHouse | `clickhouse://user:${CH_PASSWORD}@host:8123/db` | [clickhouse](docs/connectors/clickhouse.md) |
| S3-compatible | `s3://bucket/prefix?endpoint=…&key_id=${…}&secret=${…}` | [s3](docs/connectors/s3.md) |
| Google Cloud Storage | `gs://bucket/prefix?key_id=${…}&secret=${…}` | [gs](docs/connectors/gs.md) |
| HTTP(S) files | `https://example.com/data.csv` | [https](docs/connectors/https.md) |
| Local files | `file:///abs/dir`, `file://./relative` | [file](docs/connectors/file.md) |


## Configuring from the UI

Everything below is also plain YAML in the project, so the UI and the files stay interchangeable.

- **Create project.** Every choice comes from the service catalog of installed plugins: store
  types (with their capabilities and a "Use sandbox" preset where one exists), transform
  engines (those the store cannot run are disabled), connectors, sample datasets. The store
  must open or nothing is created; unreachable sources and a failed sample load are reported
  on the result screen.
- **Stores.** Add a store (its name is its SQL catalog: `name.schema.table`), test it, make
  it primary, or detach it (data stays where it is).
- **Ingestion jobs.** Pick a source, tick tables or files (or add a query/path), choose per
  target `full`, `append`, `incremental` (cursor) or `merge` (key), a schedule and a name;
  the job is saved as `pipelines/<name>.yml` and can be run at once and edited later.
- **Sources → Add source.** Pick a connector (each one comes from an installed
  plugin), fill in the generated form and save; the connection is tested right away and can
  be browsed or queried from the SQL editor. Passwords and keys typed into the form go to the
  project's `.env` — `connections.yml` only gets a `${ENV}` reference and the UI never shows
  them again. A raw URL can be entered instead ("Advanced"). Test, Browse and Delete are on
  every row; deleting leaves the secrets in `.env`.
- **Settings → Plugins.** Connectors, transform engines and dashboard providers are plugins. The page
  lists what is installed (package, version, state), lets you choose the **transform engine**
  for the next pipeline runs, enable and order the **dashboard providers**, and edit each
  plugin's settings in a form generated from its schema. Changes are saved to `plugins.yml`.
- **Web-view dashboards.** Install `platybus[superset]` or `platybus[redash]`, enable the
  provider, set its URL, and its
  dashboards appear as a tab next to the native ones, embedded in a frame with an "open in
  new tab" fallback. The external tool has to allow framing — see
  [docs/plugins/webview-dashboards.md](docs/plugins/webview-dashboards.md).

No plugins installed? `pip install 'platybus[standard]'` adds the standard set (file and
Postgres connectors, a transform engine, native dashboards); `'platybus[all]'` adds every
plugin.

## Architecture

```
CLI ─▶ server (FastAPI + scheduler + UI)
          │
   connectors ─▶ ETL runner ─▶ DuckDB engine ─▶ DuckLake catalog (Postgres | SQLite)
   (plugins)     + transform plugin (dbt | sql)
                                     │
                              object store (SeaweedFS | local | external S3)
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · decisions: [docs/adr](docs/adr/).

## Roadmap

| Milestone | Scope |
|---|---|
| M0 | Project skeleton, CLI, config models, CI |
| M1 | Object store + DuckLake catalog, `platybus sql` |
| M2 | Query engine + HTTP API |
| M3 | URL connectors |
| M4 | ETL: extracts, models, checks, scheduler |
| M5 | Web UI + dashboards |
| M6 | One-command Docker deployment |
| M7 | Docs, demo, v0.1.0 on PyPI |

Full plan (in Russian): [docs/PLAN.md](docs/PLAN.md).

## License

[MIT](LICENSE)
