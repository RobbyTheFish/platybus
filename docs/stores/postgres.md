# PostgreSQL store (`postgres`)

Plugin: `platybus-postgres` (in `platybus[standard]`) · kind: warehouse.

The project's tables live in a PostgreSQL database as **plain Postgres tables**: any
Postgres client (BI tools, applications, `psql`) can read them. DuckDB stays the engine —
it reads the sources, runs the transformations and writes the results through the DuckDB
`postgres` extension, which attaches the database **read-write** under the store's name.

The same plugin also provides the read-only PostgreSQL *source*
([connector](../connectors/postgres.md)). A connection and a store cannot share a name:
both are attached to DuckDB as catalogs.

## Settings

```yaml
# stores.yml
default: wh
stores:
  wh:
    type: postgres
    host: db.internal
    port: 5432               # default
    database: warehouse      # must exist, unless create_database is true
    user: platybus           # needs CREATE on the database
    password: ${WH_PASSWORD} # secrets live in .env
    sslmode: require         # disable | allow | prefer (default) | require | verify-ca | verify-full
    connect_timeout: 10      # seconds
    create_database: false   # true: create the database on first attach (needs CREATEDB)
```

```bash
platybus stores add wh postgres --set host=db.internal --set database=warehouse \
  --set user=platybus --set password=...       # the password is moved to .env
platybus stores add wh postgres --sandbox       # the local sandbox Postgres (port 15432)
platybus stores test wh
```

The sandbox preset gives every project its own database, `wh_<project>` (e.g.
`wh_jaffle_shop`), with `create_database: true`; see [sandbox](../sandbox.md#presets).

A failed attach or check names the server as `host:port/database` (never the
credentials), e.g. `Unable to connect to Postgres at db.internal:5432/warehouse:
timeout expired`.

The password is kept in an in-memory DuckDB secret, never in the `ATTACH` string (which
is visible in `duckdb_databases()`), never in `stores.yml` (only `${VAR}`), and it is
masked in errors, logs and the API.

## What works

Both transform engines are supported (`transforms: sql, dbt`):

| Feature | On PostgreSQL |
|---|---|
| Seeds, the four extract modes (`full`, `append`, `incremental`, `merge`) | yes |
| `table` models | yes (`CREATE OR REPLACE TABLE`, atomic) |
| `view` models | **built as tables** — the run log says `table (postgres stores have no views)` |
| `incremental` models, with or without `unique_key` | yes (`MERGE INTO` / `INSERT`) |
| Checks, `platybus sql`, the SQL editor, catalog browser | yes; `information_schema`, `pg_catalog`, `pg_toast` are hidden |
| Federated queries with other stores and connections | yes (`select ... from raw.orders join lake.raw.x ...`) |
| Snapshots / time travel | no (the Snapshots tab is hidden) |
| dbt | yes, see below |

Run history and incremental watermarks are kept in a private local DuckLake
(`.platybus/system/`), not in Postgres.

## dbt

The dbt worker attaches the same database (by replaying the store's attach statements,
credentials in memory only). Because Postgres has no views through DuckDB, the dbt
project is run from a mirror in `.platybus/dbt/project` that adds a generated
`view` materialization building such models as tables; your `macros/` are never
written. Table and incremental models use dbt-duckdb's own materializations (build
aside, swap by `ALTER ... RENAME`, delete+insert or `MERGE`). See
[dbt](../plugins/dbt.md#stores).

## Type mapping

What a DuckDB column becomes in Postgres (and reads back as). Columns the `postgres`
extension cannot write, or writes lossily, are cast by Platybus before every write
(table build, insert, merge) of seeds, extracts and SQL models:

| DuckDB | PostgreSQL | Read back as |
|---|---|---|
| `BOOLEAN` | `boolean` | `BOOLEAN` |
| `TINYINT`, `SMALLINT` | `smallint` | `SMALLINT` |
| `INTEGER` | `integer` | `INTEGER` |
| `BIGINT`, `UINTEGER` | `bigint` | `BIGINT` |
| `UBIGINT` | `numeric` | `DECIMAL(20,0)` |
| `HUGEINT`, `UHUGEINT` | `numeric(38,0)` (cast to `DECIMAL(38,0)`) | `DECIMAL(38,0)` |
| `FLOAT` / `DOUBLE` | `real` / `double precision` | `FLOAT` / `DOUBLE` |
| `DECIMAL(p,s)` | `numeric(p,s)` | `DECIMAL(p,s)` |
| `VARCHAR` | `character varying` | `VARCHAR` |
| `BLOB` | `bytea` | `BLOB` |
| `DATE`, `TIME`, `TIMESTAMP` | `date`, `time`, `timestamp` | same |
| `TIMESTAMPTZ` | `timestamp with time zone` | `TIMESTAMPTZ` |
| `INTERVAL` | `interval` | `INTERVAL` |
| `UUID` | `uuid` | `UUID` |
| `JSON` | `json` | `VARCHAR` (JSON text) |
| `INTEGER[]` (lists) | arrays (`integer[]`, ...) | `INTEGER[]` |
| `INTEGER[3]` (fixed-size arrays) | arrays (cast to `INTEGER[]`) | `INTEGER[]` |
| `ENUM(...)` | `character varying` (cast to `VARCHAR`; lists of enums to `VARCHAR[]`) | `VARCHAR` |
| `STRUCT`, `MAP`, `UNION`, lists of them | `json` (cast to `JSON`) | `VARCHAR` (JSON text) |
| lists of lists (`INTEGER[][]`) | `json` (Postgres arrays must be rectangular) | `VARCHAR` (JSON text) |

`sum()` of a `BIGINT` returns a `HUGEINT`, so totals are `numeric(38,0)` and exact. A value
outside ±(10³⁸−1) does not fit and fails the step with a conversion error instead of
being rounded. Read JSON columns with `json_extract` / `->>` in DuckDB or the `json`
operators in Postgres.

The casts apply to Platybus' own writes. The dbt engine creates tables through
dbt-duckdb: cast such columns in the model there (`to_json(s)`, `e::VARCHAR`,
`::DECIMAL(38,0)`).

## Pitfalls

- **No views.** `CREATE VIEW` through DuckDB fails as soon as the view reads another
  table (Postgres rejects DuckDB's catalog-qualified names), so view models are tables
  and are rebuilt on every run.
- **Comments.** `COMMENT ON` is not supported by the extension: do not enable dbt
  `persist_docs` for models in this store.
- **Cached catalog.** DuckDB caches the lists of schemas and tables of an attached
  Postgres database. Platybus clears it after every dbt run; a table created by another
  client appears after `CALL pg_clear_cache()` (in the SQL editor) or a server restart.
- **One transaction per database.** A DuckDB transaction can write to only one attached
  database; Platybus never mixes them, keep that in mind in hand-written multi-statement
  SQL.
- **Performance.** Data travels over the Postgres wire protocol: loading or rebuilding
  very large tables is slower than on DuckLake. Reads use the extension's parallel
  scans and filter pushdown.
- **Permissions.** The user needs `CREATE` on the database (schemas `raw`, `staging`,
  `marts`, ... are created on demand) and ownership of the tables it rebuilds.
