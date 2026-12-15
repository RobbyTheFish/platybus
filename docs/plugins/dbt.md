# dbt transform engine (`platybus-dbt`)

The `dbt` plugin builds a project's models with [dbt-core](https://docs.getdbt.com) and
[dbt-duckdb](https://github.com/duckdb/dbt-duckdb) on the same lake the rest of Platybus
uses. It is the default transform engine when installed (`pip install "platybus[dbt]"`,
part of `platybus[standard]`). Pipelines, seeds, extracts, run history, schedules and
pipeline `checks:` work exactly as described in [pipelines.md](../pipelines.md); only the
*models* step is delegated to dbt.

```bash
platybus init shop && cd shop     # with the plugin installed: a ready dbt project
platybus run demo                 # seeds -> dbt build (models + dbt tests) -> checks
platybus compile marts.sales_daily
```

## Which engine is used

1. `plugins.transform` in `plugins.yml` (written by `platybus plugins use --transform dbt|sql`
   and by the UI) or in `platybus.yml`;
2. otherwise the `PLATYBUS_TRANSFORM` environment variable (process environment or the
   project's `.env`), e.g. `PLATYBUS_TRANSFORM=sql platybus run demo`;
3. otherwise `dbt` when installed, otherwise `sql` when `platybus-sqlmodels` is installed;
   with no transform plugin installed, no model engine is active.

Switch a project to the lightweight built-in style engine and back with (install the `sql`
extra first if it is not already present):

```bash
pip install "platybus[sql]"
platybus plugins use --transform sql      # see docs/models.md
platybus plugins use --transform dbt
```

Projects created by `platybus init` (and `examples/jaffle-shop`) are written so that the
same model files run under both engines.

## Project layout

The Platybus project root **is** the dbt project:

```
platybus.yml            pipelines/   seeds/   dashboards/      <- Platybus
dbt_project.yml         models/      macros/  tests/           <- dbt
.platybus/dbt/          profiles.yml, target/, logs/           <- generated, gitignored
```

| Path | Purpose |
|---|---|
| `dbt_project.yml` | dbt project settings. `profile:` is ignored (Platybus passes its own); keep `seed-paths: []` so dbt does not treat Platybus seed CSVs as dbt seeds |
| `models/<schema>/<name>.sql` | Models; the first folder is the schema (see below) |
| `models/*.yml` | dbt properties: `sources:`, descriptions, tests |
| `macros/generate_schema_name.sql` | Makes schema names literal (see below) |
| `tests/*.sql` | Singular dbt tests |
| `.platybus/dbt/profiles.yml` | Generated profile for the project's stores — do not edit |
| `.platybus/dbt/project/` | Mirror of the dbt files plus generated store macros, only for stores without views (see [Stores](#stores)) |
| `.platybus/dbt/target/`, `logs/` | dbt artifacts (manifest, compiled SQL, `run_results.json`) and `dbt.log` |

### Projects without `dbt_project.yml`

A project written for the `sql` engine has no dbt files. The plugin still runs it: it
generates a dbt project in `.platybus/dbt/project/` and keeps it in sync on every change:

- `models/` and `macros/` are **copied** there (copies, not path references, so it behaves
  the same on Windows, macOS and Linux) — keep editing the files in the project root;
- every `source('schema', 'table')` call found in the models gets a generated source
  definition (`_platybus_sources.yml`), unless a YAML file in `models/` declares it;
- `generate_schema_name` and a `ref()` wrapper that accepts the `sql` engine's
  `ref('schema.name')` / `ref('schema', 'name')` are added, unless `macros/` defines them.

Nothing is written into the project root. To take ownership, copy
`.platybus/dbt/project/dbt_project.yml` and its `macros/` into the root (or run
`platybus init` in a scratch directory and copy `dbt_project.yml`, `macros/`,
`models/sources.yml` from there) and declare your sources.

## Schema naming

`macros/generate_schema_name.sql` (shipped in the template) replaces dbt's default
`<target schema>_<custom schema>` rule:

| Model | Relation |
|---|---|
| `models/staging/stg_orders.sql` | `staging.stg_orders` (first folder under `models/`) |
| `models/staging/shop/stg_items.sql` | `staging.stg_items` |
| `models/top.sql` | `main.top` |
| any model with `config(schema='finance')` or `+schema: finance` | `finance.<name>` — used as written, no prefix |

An existing dbt project without this macro keeps dbt's own naming (`main_staging`, ...);
Platybus then shows and selects models by the schemas dbt reports.

Model ids everywhere in Platybus (`--select`, checks, `/api/models`, run steps) are
`schema.alias` — the relation in the lake.

## Sources

Tables loaded by pipeline **seeds** and **extracts** are dbt *sources*. Declare them once:

```yaml
# models/sources.yml
version: 2
sources:
  - name: raw            # schema in the lake (override with `schema:`)
    tables:
      - name: orders     # seeds/orders.csv -> raw.orders
```

dbt seeds are not used: the pipeline's `seeds:` section loads the CSV files in `seeds/`
(that is why the template sets `seed-paths: []`).

## How a pipeline run maps to dbt

- The profile is generated from the project's [stores](../stores/README.md): an
  in-memory DuckDB (`path: ":memory:"`, `TimeZone=UTC`) whose `database` is the primary
  store. The stores are attached inside the dbt worker by a dbt-duckdb plugin that
  replays exactly the statements the core engine uses (`StoreBackend.attach_sql()`:
  extensions, secrets, `ATTACH`) — for DuckLake the catalog, `DATA_PATH` and an S3 secret,
  for PostgreSQL the server. **No connection details are written to disk**: the
  statements reach the worker in its environment (over its stdin), never in
  `profiles.yml`, `target/` or the logs.
- The models selected by the pipeline (`transform.select` / `exclude`, or `--select`; the
  Platybus [selection syntax](../models.md#selection)) are built by **one**
  `dbt build --select <exactly those nodes>` — `dbt run` when tests are off — with
  `--full-refresh` when requested and `--vars` = `vars` from `platybus.yml` overridden by
  the pipeline's `vars`.
- Each model is one run step (`schema.name`); rows are reported for tables and
  incremental models. A model that fails stops the run with dbt's error message.
- **dbt tests are check steps.** Every dbt test attached to a selected model (and every
  singular test whose models are all selected) runs right after the last model it reads.
  A failing test with `severity: error` fails the run; `severity: warn` is recorded as a
  warning. As in `dbt build`, models downstream of a failed test are skipped — the run
  stops there. Pipeline `checks:` still run after all models.
- dbt's warnings, errors and its summary line are copied into the run log; the full dbt log
  is in `.platybus/dbt/logs/dbt.log`.
- `platybus compile MODEL`, the UI and `GET /api/models/{schema}/{name}` show dbt's compiled
  SQL (`dbt compile`, run once per change of the project).

dbt runs in a separate **worker process** (never inside the server): its logging and
global state cannot affect Platybus, and cancelling a run stops the process. The worker is
kept for `keep_alive` seconds after its last command, because importing dbt takes seconds;
it exits with the server or CLI. The parsed project (`dbt parse`) is cached in memory and
in `.platybus/dbt/target/` keyed by the modification times of the dbt files, so listing
pipelines and models does not start dbt unless a file changed.

Pipeline `checks:` with custom SQL may use `{{ ref('model') }}`, `{{ ref('schema.model') }}`,
`{{ source('schema', 'table') }}` and `{{ var('name') }}`; they are resolved against the
dbt manifest by Platybus (dbt macros are not available there).

## Settings

```yaml
# platybus.yml
plugins:
  transform: dbt          # optional when the plugin is installed
  settings:
    dbt:
      tests: true         # run dbt tests as check steps (dbt build); false = dbt run
      threads: 1          # dbt threads; ignored with the SQLite catalog (always 1)
      target_path:        # dbt artifacts, default .platybus/dbt/target
      extra_args: []      # appended to dbt build/run, e.g. ["--fail-fast"]
      keep_alive: 300     # seconds an idle dbt worker is kept; 0 = new process per command
```

## Running dbt yourself

`dbt deps` works as usual (`packages.yml` -> `dbt_packages/`, add it to `.gitignore`).
The generated profile cannot be used by the plain dbt CLI: it holds no connection
details, which `platybus run` hands to its own dbt worker. Use `platybus run` /
`platybus compile`, or write your own profile for ad-hoc dbt commands.

## Stores

dbt builds in the project's **primary store**; the other stores are attached too, so
models can read `store.schema.table`. A store type declares which engines it supports
(`transforms` in `platybus stores types`):

| Store | dbt | Notes |
|---|---|---|
| `ducklake` | yes | unchanged dbt-duckdb behaviour; threads forced to 1 with a SQLite catalog |
| `postgres` | yes | `view` models are built as tables (the run log says `table (postgres stores have no views)`); see [postgres](../stores/postgres.md) |
| `iceberg` | yes | `view` models are built as tables; `table` models are rebuilt with DROP + CREATE (not atomic, the table's snapshot history restarts — the `sql` engine rebuilds atomically); incremental `append` / `delete+insert` are Iceberg commits on the same table. Model columns of types Iceberg lacks (`SMALLINT`, `JSON`, ...) must be cast in the model; see [iceberg](../stores/iceberg.md#dbt) |
| `duckdb` | no | a DuckDB file has one writer process; dbt fails fast with a message — use the `sql` engine |
| other plugin stores | when they declare it | any store with `attach_sql()` can be attached; stores without views or atomic replace get the macros below |

When a store lacks something dbt-duckdb's materializations use (views; table swap by
rename), Platybus adds generated root-project macros (`_platybus_store_macros.sql`):
`view` becomes a table, and on stores without atomic replace `table` / `incremental`
are rebuilt in place (DROP + CREATE; incremental: `append` / `delete+insert`). dbt only
lets the root project override materializations, and Platybus never writes into your
`macros/`, so the dbt files are mirrored to `.platybus/dbt/project` (a copy refreshed
before every command; model ids and paths are unchanged) and dbt runs there. A
materialization you define yourself wins over the generated one.

After each dbt invocation the engine's store caches are refreshed (the Postgres
extension caches table lists), so the server sees what dbt created at once.

## Differences from the `sql` engine

| | `dbt` | `sql` |
|---|---|---|
| Model names | unique per project (`ref('name')`) | unique per schema (`ref('schema.name')`) |
| `ref('schema.name')` | only in generated projects (see above) and in pipeline checks | yes |
| Sources | must be declared in YAML (synthesized for generated projects) | free-form |
| `config()` keys | everything dbt supports (aliases, hooks, contracts, incremental strategies…) | `materialized`, `schema`, `unique_key`, `tags` |
| Macros, packages, dbt tests | yes | no |
| Start-up cost per run | seconds (dbt import + parse) | none |

## Limitations

- **Speed.** A cold `platybus run` pays for starting dbt (import, parse); inside a running
  server the worker stays warm and only the first run after `keep_alive` is slow.
- **SQLite catalog (lite mode) = one writer.** dbt threads are forced to 1, and a dbt run
  overlapping with another write to the lake (a second pipeline's seed or extract, a
  write from the SQL editor) can fail with `database is locked`; rerun the pipeline.
  Reads are never blocked: the server's engine sees dbt's results as soon as each model
  commits. Use full mode (Postgres catalog) for concurrent pipelines.
- dbt **seeds**, **snapshots**, **unit tests**, tests on sources alone and exposures are not
  run by pipeline runs (run them with the dbt CLI, see above).
- Python models are passed through to dbt-duckdb. Platybus's in-place materializations for
  stores without atomic table replacement support SQL models only.
- A dbt parse error (bad Jinja, unknown `ref`) makes every model of the project
  unavailable until fixed — that is how dbt works; the error is shown on the pipeline.
- `--select` lists nodes on the command line: selections of many hundreds of models that
  are neither "all models" should use schemas split across pipelines.
- dbt `persist_docs` does not work on PostgreSQL stores (no `COMMENT ON` through DuckDB).
- Environment changes that affect the lake connection restart the worker; other changed
  variables reach dbt (`env_var()`) on the next command.
