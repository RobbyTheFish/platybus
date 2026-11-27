# Stores

A *store* is where a project's tables live. DuckDB is always the query and ETL engine;
each store is attached to it as a catalog under its own name, so one project can hold
several stores and query across them.

| Type | Kind | What it is | Needs | Docs |
|---|---|---|---|---|
| `ducklake` | lakehouse | Parquet files in a folder or S3 bucket, metadata in SQLite or Postgres. ACID, snapshots, time travel | nothing (built in) | below |
| `iceberg` | lakehouse | Apache Iceberg tables through a REST catalog | `platybus-iceberg`, a REST catalog and an object store | [iceberg.md](iceberg.md) |
| `duckdb` | warehouse | One local DuckDB file: full SQL and views, zero setup | nothing (built in) | below |
| `postgres` | warehouse | A PostgreSQL database | `platybus-postgres` | [postgres.md](postgres.md) |

`platybus stores types` lists what is installed; the same catalog is at
`GET /api/services`. ClickHouse is a *source* ([connector](../connectors/clickhouse.md)),
not a store: DuckDB cannot attach it as a writable catalog.

## `stores.yml`

```yaml
default: lake                 # primary store: target of pipelines and models
stores:
  lake:
    type: ducklake
  wh:
    type: postgres
    host: db.internal
    database: dwh
    user: dwh
    password: ${WH_PASSWORD}  # secrets live in .env
```

- The **primary** store is what un-qualified names mean: `raw.orders` is
  `lake.raw.orders`. Seeds, ingestion jobs and models write to it.
- Any other store is addressed as `store.schema.table`:
  `select ... from raw.orders o join wh.public.customers c using (customer_id)`.
- Settings keep `${ENV}` references and are resolved when the store is opened; a broken
  secondary store is reported (`platybus stores`, the Store page) without stopping the
  project. A primary store that cannot be opened stops it.
- Without `stores.yml` a project has one DuckLake store named `lake`, configured by
  `storage:` / `catalog:` in `platybus.yml`.

Manage stores from the UI (Store page), the API (`/api/projects/{id}/stores`) or:

```bash
platybus stores                         # list with status
platybus stores add wh duckdb --set path=data/wh.duckdb
platybus stores add ice iceberg --sandbox      # point at the local sandbox
platybus stores test
platybus stores rm wh                   # the data itself is left where it is
```

Changing the primary store (`default:`) does not move tables, and run history starts
fresh in the new store's state.

## Capabilities

Stores differ in what they support through DuckDB. Pipelines and SQL models adapt, so
the same project runs on any of them:

| Capability | DuckLake | DuckDB | Iceberg | PostgreSQL | When missing |
|---|---|---|---|---|---|
| `replace_table` — atomic `CREATE OR REPLACE TABLE` | yes | yes | no¹ | yes | DROP + CREATE: a failure in between leaves the table missing until the next run |
| `views` | yes | yes | no | no | `view` models are built as tables (the run log says so) |
| `merge` — `MERGE INTO` | yes | yes | yes | yes | DELETE + INSERT in one transaction |
| `snapshots` — time travel | yes | no | yes | no | the Snapshots tab is hidden |

¹ Not in SQL, but ETL rebuilds (seeds, `full` extracts, `table` models with the `sql`
engine) replace an existing Iceberg table atomically in one catalog commit that keeps
its snapshot history and evolves its schema ([iceberg.md](iceberg.md#rebuilds)).

Which transform engines work on a store type is part of the catalog (`transforms`);
"Create project" only offers compatible ones.

## Where Platybus keeps its own tables

Run history and incremental watermarks (`platybus_meta.runs`, `.watermarks`) live in
the primary store when it is DuckLake. For any other primary store they are kept in a
private local DuckLake under the project's `.platybus/system/`, attached as
`platybus_system` — these tables see many small updates, which neither Iceberg nor a
remote warehouse is a good place for.

## Built-in types

### `ducklake`

| Setting | Meaning |
|---|---|
| `storage` | Where Parquet goes: `s3://bucket/prefix?endpoint=...&region=...&key_id=...&secret=...` or `file:///path`. Empty: a directory under `.platybus/` |
| `catalog` | Metadata: `postgres://user:${PASSWORD}@host:5432/db` or `sqlite:///path`. Empty: a SQLite file under `.platybus/` |
| `metadata_schema` | Postgres catalogs only: the schema holding the metadata tables (created when missing), so several lakes can share one catalog database. Empty: the database's default schema |

With no settings it needs nothing at all, which makes it the default. A SQLite catalog
allows one writer at a time; use a Postgres catalog when several processes write.
Two lakes are separate only if both their `storage` prefix and their metadata
(`catalog` database or `metadata_schema`) differ.

### `duckdb`

| Setting | Meaning |
|---|---|
| `path` | Database file, absolute or relative to the project. Empty: `.platybus/stores/<name>.duckdb` |
| `read_only` | Attach read-only |

A DuckDB file has one writer *process*: while the server is running, use it (not
`--local`), and the dbt engine — which builds in its own process — is not available.
Use the `sql` transform engine with this store.

## Writing a store type

A store type is a `StoreSpec` contributed through `Plugin.stores`
([plugins](../plugins/README.md)): a settings model (the UI renders its JSON Schema as a
form), declared capabilities and a factory returning a `StoreBackend` whose
`attach_sql()` lists the statements that attach it (`INSTALL`/`LOAD`, `CREATE SECRET`,
`ATTACH`). Setting names that are secrets (`password`, `token`, `..._secret_access_key`,
…) are moved to `.env` automatically. `src/platybus/stores/builtin.py` has two complete
examples.
