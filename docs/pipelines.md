# Pipelines

A pipeline is a YAML file in `pipelines/`. One run executes, in order:

1. **seeds** — CSV files from `seeds/` loaded into lake tables;
2. **extract** — copies from connections (`connections.yml` or inline URLs) into lake tables;
3. **transform** — models from `models/` in dependency order, built by the project's
   transform engine: [dbt](plugins/dbt.md) by default (its tests become check steps),
   or the `sql` engine (see [models.md](models.md));
4. **checks** — data quality tests.

Run it with `platybus run NAME` (or the UI / `POST /api/pipelines/NAME:run`); schedule it
with `schedule:`. JSON Schema for editors: `platybus dev schema --out .platybus/schemas`
(`pipeline.schema.json`).

```yaml
# pipelines/orders.yml
name: orders                      # default: file name
description: Shop orders and the sales mart.
schedule: "0 * * * *"             # cron (5 fields); omit to run only on demand
vars: { currency: EUR }           # var('currency') in models; overrides platybus.yml vars

seeds:
  - orders                        # seeds/orders.csv -> raw.orders
  - { name: fx_rates, into: ref.fx_rates }

extract:
  - from: shop                    # connection name or inline URL
    query: select * from public.orders
    into: raw.orders_live
    mode: incremental
    cursor: updated_at
    key: id
  - from: https://example.com/fx.csv
    into: raw.fx
    mode: full

transform:
  select: ["staging.*", "+marts.sales_daily"]
  exclude: ["tag:slow"]
  full_refresh: false

checks:
  - model: marts.sales_daily
    not_null: [day, revenue]
    unique: [day]
  - model: stg_orders
    accepted_values: { status: [placed, shipped, completed] }
    severity: warn
  - name: no_negative_amounts
    sql: select * from {{ ref('stg_orders') }} where amount < 0
```

## Seeds

`seeds: [name, ...]` loads `seeds/<name>.csv` with DuckDB `read_csv_auto` into
`raw.<name>` (`-`/`.` in the name become `_`). The object form `{name, into}` picks the
target table. Seeds are fully replaced on every run.

## Extract steps

| Key | Description |
|---|---|
| `from` | Connection name from `connections.yml` or an inline URL (`${ENV}` allowed) |
| `query` / `table` / `path` | What to read: a query in the source dialect, `schema.table`, or a path/glob relative to the URL (stores, files, http) — at most one |
| `format` | `csv` \| `parquet` \| `json` for `path` (default: from the extension) |
| `into` | Target lake table `schema.table` (schema created if missing) |
| `mode` | `full` (default) \| `append` \| `incremental` \| `merge` |
| `cursor` | Monotonic column for `incremental` (required) or `merge` (optional) |
| `key` | Column or list of columns for `merge` (required) / `incremental` upserts |
| `retries` | Retries with exponential backoff (1s, 2s, 4s… max 30s), default `2` |
| `timeout` | Seconds per attempt (default: none) |
| `options` | Connector-specific read options |
| `name` | Step name in run history (default: `into`) |

Rows are first staged in a temporary table, then loaded:

| Mode | First run | Later runs |
|---|---|---|
| `full` | `CREATE OR REPLACE TABLE` | same (replace) |
| `append` | create table | `INSERT` all rows |
| `incremental` | create table with all rows | `INSERT` rows with `cursor > watermark`; with `key`: upsert (`MERGE INTO`) |
| `merge` | create table | `MERGE INTO … ON key` (update matched, insert new); with `cursor`: only rows past the watermark |

Connectors with the *attach* strategy (databases, S3, files) get the query pushed down
into DuckDB; *read* connectors stream Arrow batches. The watermark filter is passed to
the connector (`ReadRequest.cursor`) for push-down and applied again in DuckDB.

### Watermarks and idempotency

The high-water mark of an incremental step is the maximum `cursor` value loaded, stored
per `(pipeline, target)` in `platybus_meta.watermarks` (value + DuckDB type):

```bash
platybus sql "select * from platybus_meta.watermarks"
```

Watermarks are committed immediately after each extract's rows are loaded. If a later model
or check fails, the next run continues after the committed watermark instead of re-extracting
those rows. A crash between the target write and its watermark commit can still require replay:
`merge`, `full` and incremental steps with a `key` are idempotent under re-extraction; plain
`append`/`incremental` without `key` may duplicate rows in that case — add a `key` when that
matters.

If the target table is dropped, the next run loads everything again. `--full-refresh`
ignores watermarks and replaces the target.

## Transform

`transform.select` / `exclude` use the [selection syntax](models.md#selection); without
`select` every model is built; without a `transform` section no models are built.
`platybus run NAME --select ...` overrides `select` (and `exclude`) for one run and then
only runs checks on the models it built (checks on plain tables always run; custom SQL
checks run when every model they `ref()` was built).
`full_refresh: true` (or `--full-refresh`) rebuilds incremental models.

## Checks

Each listed column (or column set) is one check; a check is a query returning failing
rows and passes when it returns none.

| Key | Fails for |
|---|---|
| `not_null: [col, ...]` | rows where the column is NULL |
| `unique: [col, [a, b], ...]` | duplicate values / combinations |
| `accepted_values: {col: [v, ...]}` | non-NULL values outside the list (compared as text) |
| `sql: ...` | any row returned (Jinja: `ref`, `source`, `var`) |
| `severity` | `error` (default) fails the run; `warn` records a warning |

`model` is a model (`marts.sales_daily` or a unique name like `stg_orders`) or any lake
table (`raw.orders`). Check results show the number of failing rows and a sample.

## Runs and history

Each run is recorded in `platybus_meta.runs` with trigger (`manual`, `schedule`, `api`,
`cli`), status (`queued`, `running`, `success`, `failed`), per-step statistics (JSON in
`stats`: name, kind, status, rows, duration, message) and a text log. Error messages are
masked (no secrets). One run per pipeline executes at a time; starting another returns
HTTP 409 / an error. Runs left `running` by a crashed server are marked failed on start.

```bash
platybus run orders                   # progress per step; exit code 2 if the run fails
platybus runs --pipeline orders       # history
platybus runs show RUN_ID --log       # steps and log
```

## Schedules

The server (`platybus up`) runs cron schedules with APScheduler in the time zone of
`platybus.yml` → `scheduler.timezone`; `scheduler.enabled: false` turns schedules off
(manual runs still work). Pipeline files are re-read every minute, so edits to
`schedule:` apply without a restart. A scheduled run is skipped while the same pipeline
is still running.
