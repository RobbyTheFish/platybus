<p align="center">
  <img src="assets/logo.png" alt="Platybus" width="420">
</p>

<p align="center">
  <b>A compact data platform in one command:</b> S3 object storage · lakehouse tables · ETL · dashboards.
</p>

> **Status:** early design phase — see the [roadmap](docs/PLAN.md). Nothing is installable yet.

## Why

Standing up even a small analytics stack usually means wiring MinIO, a warehouse,
Airflow, dbt and Superset together. Platybus packs the essentials into a single Python
package that starts like `dbt` or `airflow standalone`:

```bash
uv tool install platybus
platybus init my-lake && cd my-lake
platybus up --lite          # no Docker: local storage + SQLite catalog
# or
platybus up                 # docker compose: SeaweedFS (S3) + Postgres catalog + Platybus
```

Try the bundled demo (the classic dbt jaffle-shop):

```bash
platybus init shop --example jaffle-shop && cd shop
platybus run jaffle                                   # seeds -> staging views -> marts -> checks
platybus sql "select * from marts.orders_daily order by day desc limit 7"
platybus runs                                         # run history
```

Pipelines and models: [docs/pipelines.md](docs/pipelines.md), [docs/models.md](docs/models.md),
CLI: [docs/cli.md](docs/cli.md).

## Features (planned)

- **Built-in S3** — SeaweedFS in full mode, local FS in lite mode, or any external S3 by URL.
- **Relational analytical tables** — DuckDB + [DuckLake](https://ducklake.select): Parquet on S3, ACID, snapshots, time travel.
- **Connect anything by URL** — `postgres://`, `mysql://`, `sqlite:///`, `s3://`, `gs://`, `https://…csv|parquet`.
- **ETL as code** — YAML pipelines (full / append / incremental / merge), dbt-style SQL models with `ref()`, checks, cron schedules.
- **Dashboards as code** — YAML + SQL, rendered with ECharts; SQL editor and catalog browser in the web UI.

```yaml
# connections.yml
shop: postgres://analyst:${PG_PASSWORD}@db.local:5432/shop
partner: s3://partner-bucket/exports?endpoint=https://s3.example.com&region=eu-1
```

## Architecture

```
CLI ─▶ server (FastAPI + scheduler + UI)
          │
   connectors ─▶ ETL runner ─▶ DuckDB engine ─▶ DuckLake catalog (Postgres | SQLite)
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
