# Platybus

**A hub for small data platforms.** Create a project, pick where its tables live, connect
sources, build models — from a cloud-console-style UI, the CLI or plain YAML.

![Platybus UI: create a project, load sample data, query it](assets/demo.gif)

Standing up even a small analytics stack usually means wiring object storage, a warehouse, an
orchestrator, dbt and a BI tool together. Platybus packs that into one process with a small
core and everything optional as a plugin.

One Platybus server is a **hub** of **projects**. Each project is a data platform of its own,
built from three kinds of services:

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

## Where to go next

<div class="grid cards" markdown>

- **[Quickstart](quickstart.md)** — install, start a hub, create a project and query it.
- **[Hub and projects](hub.md)** — how projects, stores, ingestion and transforms fit together.
- **[Stores](stores/README.md)** — DuckLake, DuckDB, [Iceberg](stores/iceberg.md) and
  [PostgreSQL](stores/postgres.md).
- **[Pipelines](pipelines.md)** and **[models](models.md)** — ETL as code, dbt or plain SQL.
- **[Connectors](connectors/postgres.md)** — sources by URL.
- **[Plugins](plugins/README.md)** — everything optional, and how to write your own.
- **[CLI reference](cli.md)** and **[deployment](deployment.md)**.
- **[Benchmark](benchmark.md)** — TPC-H timings and resource usage.

</div>

## Install

```bash
pip install "platybus[standard]"     # dbt, dashboards, Postgres, files, samples, assistant and skills
platybus hub init myhub && cd myhub
platybus up -d                       # http://127.0.0.1:8765
```

`platybus[all]` installs every plugin. Working from a checkout instead is described in the
[quickstart](quickstart.md).
