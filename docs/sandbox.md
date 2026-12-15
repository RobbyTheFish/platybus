# Sandbox

The sandbox is a set of local containers that emulate the systems a project talks to:
an S3 object store, a Postgres server (warehouse, DuckLake catalog and a sample source
database) and, from plugins, more (ClickHouse, Spark, an Iceberg REST catalog, ...). It
plays the role cloud emulators play for a cloud SDK: try a store type or a connector end
to end without an account or credentials of your own. BI tools (Superset, Redash) are
there too, **on demand**: they start only when you ask for them.

Store types and connectors that support it ship a **sandbox preset** — the settings that
point at these containers — so `--sandbox` (CLI) or the *Use sandbox* switch (UI) fills
them in.

```bash
platybus sandbox up                     # start everything (images are pulled on first use)
platybus projects create shop --store ducklake --sandbox --template demo
platybus -P shop run demo
platybus sandbox status
platybus sandbox down                   # stop; --volumes also deletes the sandbox data

platybus sandbox up superset            # an on-demand BI tool (not part of a plain `up`)
platybus sandbox down superset          # stop just that one
```

Docker (Docker Desktop or Docker Engine with the compose plugin) must be installed and
running. Without it every sandbox command says so clearly; `platybus sandbox status` and
`GET /api/sandbox` still answer (`available: false` and the reason).

## Services

| Service | Kind | Host port | Image | What it holds |
|---|---|---|---|---|
| `s3` | storage | `127.0.0.1:18333` | `chrislusf/seaweedfs:4.47` | bucket `platybus` (created by an init container) |
| `postgres` | warehouse | `127.0.0.1:15432` | `postgres:16-alpine` | databases `warehouse` (empty), `shop` (sample source), `lake_catalog` (DuckLake metadata, a schema per project), `wh_<project>` (one per project on the warehouse preset) |
| `clickhouse` | source | `127.0.0.1:18123` (HTTP) | `clickhouse/clickhouse-server:25.8` | database `analytics`, table `events` (5000 rows); plugin `platybus-clickhouse` |
| `spark` | source | `127.0.0.1:18002` (Spark Connect) | `apache/spark:4.3.0` | database `demo`, table `orders` (5000 rows, nested columns); plugin `platybus-spark` |
| `iceberg` | catalog | `127.0.0.1:18181` | `apache/iceberg-rest-fixture:1.10.1` | REST catalog with a SQLite registry on `iceberg-catalog` and warehouse `s3://platybus/iceberg/`; plugin `platybus-iceberg` |
| `superset` *(on demand)* | bi | `127.0.0.1:18088` | `apache/superset:6.1.0` | admin `platybus`, the `shop` database registered as *Sandbox shop*; plugin `platybus-superset` |
| `redash` *(on demand)* | bi | `127.0.0.1:18500` | `redash/redash:26.9.0` (+ `redash-redis`) | admin `platybus@example.com`, API key `platybus-sandbox-redash-api-key`, data source *Sandbox shop*; plugin `platybus-redash` |

Plugins add more through `Plugin.sandbox` (see [plugins/README.md](plugins/README.md));
`platybus sandbox status` lists everything installed, with the plugin that contributes it.

### On-demand BI tools

`superset` and `redash` are heavy (a BI server each, ~1 GB of images) and only needed to
try the [web-view dashboard providers](plugins/webview-dashboards.md), so they are **on
demand**: `platybus sandbox up` and **Start all** leave them out, and a sandbox without
them still counts as *running*. Start one by name — `platybus sandbox up superset`, or
**Start** in its row on the Sandbox page — and stop it the same way
(`platybus sandbox down redash` also stops `redash-redis`, which nothing else uses).

- **Superset** keeps its metadata in SQLite on the `superset-data` volume. The first start
  runs the migrations and takes about 1.5 minutes; it also installs the Postgres driver
  into that volume (the image ships without one) and registers the sandbox `shop` database.
  Framing is allowed for the Platybus UI: on `127.0.0.1` both are the same site, so the
  Superset session works inside the Dashboards tab — open Platybus as `127.0.0.1`, not
  `localhost`, for that.
- **Redash** runs its web server, an RQ worker and the scheduler in one container, with
  its metadata in a `redash` database on the sandbox Postgres and its queue in
  `redash-redis`. A setup script creates the admin, a fixed API key and the *Sandbox shop*
  data source on every start (idempotently).
- On the **Plugins** page, the Superset and Redash settings forms have **Use sandbox**,
  which points the provider at these containers in one click.

Every service uses the same development credentials: user `platybus`, password
`platybus-sandbox` (S3: access key `platybus`, secret `platybus-sandbox`, region
`us-east-1`, path-style URLs). **Every port is bound to 127.0.0.1 only**; never reuse
these credentials elsewhere.

### Sample source data

`postgres` / database `shop` is seeded with the jaffle-shop source tables, each with an
`updated_at` column for incremental loads:

| Table | Rows | Columns |
|---|---|---|
| `public.customers` | 100 | `id`, `first_name`, `last_name`, `updated_at` |
| `public.orders` | 1000 | `id`, `user_id`, `order_date`, `status`, `updated_at` |
| `public.payments` | 1200 | `id`, `order_id`, `payment_method`, `amount` (cents), `updated_at` |

It is exactly what `examples/jaffle-shop/pipelines/jaffle_pg.yml` reads:

```bash
platybus init shop --example jaffle-shop && cd shop
platybus connect add shop 'postgres://platybus:platybus-sandbox@127.0.0.1:15432/shop'
platybus run jaffle_pg
```

`clickhouse` / `analytics.events` holds 5000 deterministic clickstream rows
(`event_id`, `event_time`, `user_id`, `event_type`, `page`, `country`, `device`,
`revenue`); the ClickHouse connector's sandbox preset points at it.

`spark` / `demo.orders` holds 5000 deterministic orders (`order_id`, `customer_id`,
`status`, `amount`, `ordered_at`, a `shipping` struct and an `items` array), kept in a Hive
metastore on the service's volume; the Spark connector's sandbox preset points at it.

The seed scripts are idempotent: they run on every start and never duplicate rows.

## Presets

| Where | Preset |
|---|---|
| store `ducklake` | Parquet in `s3://platybus/ducklake/<project>/` on the sandbox S3, metadata in `postgres` / `lake_catalog`, schema `lake_<project>` |
| store `postgres` | `postgres` / database `wh_<project>` (created on first use) |
| connector `postgres` | `postgres` / database `shop` (the sample source, shared) |
| connector `clickhouse` | `127.0.0.1:18123`, database `analytics` |
| connector `spark` | `sc://127.0.0.1:18002`, database `demo` |
| plugins | e.g. the Iceberg store type on the sandbox REST catalog + S3 (see its docs) |

DuckLake and PostgreSQL store presets are **per project**: `<project>` is the project's id
with `-` turned into `_` (`jaffle-shop` → `jaffle_shop`; other names are lower-cased, with a
short hash added when characters had to be replaced or the name is longer than 40 characters).
Projects on those presets never see each other's tables, even though they share the containers.
The metadata schema (DuckLake creates it) and the warehouse database (the store creates it,
`create_database: true`) appear the first time the project attaches its store; nothing has to
be prepared in the sandbox. The sandbox Iceberg REST fixture instead has one shared catalog
and namespace registry, so projects on that catalog can see each other's tables.

Preset settings are written to the project's `stores.yml` when the store is added, with
`{project}` already replaced; the service catalog (`GET /api/services`) shows them with the
placeholder.
The sample sources (`shop`, `analytics`) are shared on purpose: they are read-only.

Projects created before presets were per project keep their settings (the shared
`s3://platybus/ducklake/` lake, database `warehouse`) until you change them.

## Commands and API

| CLI | API |
|---|---|
| `platybus sandbox up [SERVICE...] [--wait/--no-wait]` | `POST /api/sandbox:start` `{services?: [str]}` → 202 |
| `platybus sandbox down [SERVICE...] [--volumes]` | `POST /api/sandbox:stop` `{services?: [str], volumes?: bool}` |
| `platybus sandbox status [--json]` | `GET /api/sandbox` |
| `platybus sandbox logs SERVICE [-n N]` | `GET /api/sandbox/logs?service=&tail=100` |

Naming services starts them together with what they depend on (`platybus sandbox up
iceberg` also starts `s3`); without names every service but the on-demand ones starts.
Naming services on `down` stops only those, plus the on-demand services they depend on
that nothing else uses. The CLI waits until the services are healthy and seeded
(`--no-wait` returns once the containers are created). The API starts in a background
thread and answers `202` at once; poll `GET /api/sandbox` until `state` is `running`
(`partial` when only some services were started) or `error` (with `error` saying why).

`GET /api/sandbox` answers:

```json
{
  "available": true, "reason": null, "state": "running", "error": null,
  "services": [
    {"name": "s3", "title": "S3 object store (SeaweedFS)", "kind": "storage",
     "description": "...", "image": "chrislusf/seaweedfs:4.47", "plugin": "core",
     "state": "running", "healthy": true, "ports": [18333],
     "endpoints": {"endpoint": "http://127.0.0.1:18333", "bucket": "platybus"},
     "depends_on": [], "on_demand": false}
  ]
}
```

`state` of a service: `running`, `starting` (created, or its healthcheck / seed has not
finished), `exited` or `missing` (no container). `healthy` means running, passing its
healthcheck and seeded. Unknown service names are `404`; Docker unavailable on start is
`400` (`sandbox_unavailable`). Logs have credentials redacted.

## How it runs

The sandbox is **one docker compose project per machine**, named `platybus-sandbox`.
`platybus sandbox` renders the compose file from the service definitions on every call
and writes it, with the files of the init containers, to a per-user state directory:
`~/.platybus/sandbox` (override with `PLATYBUS_SANDBOX_DIR`). It is per user rather than
per hub because the host ports are fixed: every hub, project and CLI call on the machine
must address the same containers. The directory holds only generated files; the data
lives in named Docker volumes (`platybus-sandbox_s3-data`, ...), removed by
`platybus sandbox down --volumes`.

Each service has a healthcheck; dependants wait for `service_healthy`, and one-shot init
containers (bucket creation, seed SQL) run after their service is healthy and must exit
successfully before dependants start.

If a port is taken (e.g. by your own Postgres on 15432), `up` fails with a hint; stop
the other program or the sandbox service that clashes.
