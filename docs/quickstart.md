# Quickstart

## Install

From PyPI:

```bash
pip install "platybus[standard]"     # or: uv tool install "platybus[standard]"
```

The `standard` extra brings the plugins a new project expects: dbt, native dashboards,
PostgreSQL, file sources, sample datasets, the AI assistant and bundled skills.
`platybus[all]` installs every plugin.

From a checkout — requirements: [uv](https://docs.astral.sh/uv/), Node.js ≥ 20.18 (to build
the UI), Docker only for the sandbox and the integration tests:

```bash
git clone https://github.com/RobbyTheFish/platybus.git && cd platybus
uv sync --all-packages --all-extras          # core + every plugin in plugins/
cd web && npm ci && npm run build && cd ..   # web UI, bundled into the Python package
```

The commands below use `uv run platybus` as in a checkout; with a PyPI install drop `uv run`.

## 1. Start a hub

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

More about projects and their services: [the hub](hub.md).

## 2. Try Iceberg or PostgreSQL with the sandbox

This optional section needs the Iceberg and ClickHouse plugins. With PyPI, install
`platybus[standard,iceberg,clickhouse]` instead of `standard` (or use `platybus[all]`); the
checkout installation above already includes every plugin.

```bash
uv run platybus sandbox up        # S3, Postgres, ClickHouse, Iceberg REST catalog (first start pulls images)
uv run platybus sandbox status
```

In the wizard choose **Apache Iceberg** or **PostgreSQL** and click **Use sandbox**; the store
settings are filled in for the local containers. The sandbox Postgres also has a `shop`
database with source data for ingestion jobs. Details: [sandbox](sandbox.md),
[stores](stores/README.md).

## 3. Stop

```bash
uv run platybus down
uv run platybus sandbox down      # --volumes also deletes the sandbox data
```

## A single project without a hub

```bash
uv run platybus init .tmp/demo --example jaffle-shop && cd .tmp/demo
uv run platybus up --lite -d      # no Docker: local files + SQLite catalog
uv run platybus run jaffle        # seeds -> models -> checks
uv run platybus sql "select * from marts.orders_daily order by day desc limit 7"
```

`platybus up` without `--lite` runs the project with Docker Compose (SeaweedFS + Postgres +
Platybus): see [deployment](deployment.md).

## Next steps

- [Pipelines](pipelines.md): extracts in four load modes, schedules, checks.
- [Models](models.md) with [dbt](plugins/dbt.md) or the plain SQL engine.
- [Dashboards](dashboards.md) as code.
- [Sample datasets](datasets.md), including TPC-H — see the [benchmark](benchmark.md).
