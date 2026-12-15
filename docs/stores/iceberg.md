# Apache Iceberg store

Type: `iceberg` · kind: lakehouse · plugin: `platybus-iceberg`
(`pip install 'platybus[iceberg]'`) · transform engines: `sql`, `dbt`.

Tables are [Apache Iceberg](https://iceberg.apache.org) tables: Parquet data files in an
object store, registered in an **Iceberg REST catalog** (Apache Polaris, Lakekeeper,
Nessie, Gravitino, AWS Glue / S3 Tables, the reference REST server, ...). Spark, Trino,
Flink, Snowflake and others read the same tables. DuckDB's `iceberg` extension attaches
the catalog and reads and writes the tables natively; Platybus builds the `ATTACH` and
adapts ETL to what the extension supports.

Verified with DuckDB 1.5 against `apache/iceberg-rest-fixture` 1.10.1 over SeaweedFS
(`tests/integration/stores/test_iceberg.py`, dbt: `plugins/platybus-dbt/tests/test_dbt_iceberg.py`)
and against Apache Polaris 1.9 with OAuth2 client credentials
(`tests/integration/stores/test_iceberg_polaris.py`, see [Polaris](#apache-polaris)).

## Settings

```yaml
# stores.yml
default: ice
stores:
  ice:
    type: iceberg
    uri: https://catalog.example.com/api/catalog
    warehouse: analytics
    client_id: platybus
    client_secret: ${ICE_CLIENT_SECRET}
    scope: PRINCIPAL_ROLE:ALL
    s3_endpoint: https://s3.example.com
    s3_access_key_id: ${ICE_S3_KEY}
    s3_secret_access_key: ${ICE_S3_SECRET}
```

| Setting | Meaning |
|---|---|
| `uri` | **Required.** REST catalog endpoint, the part before `/v1/...` |
| `warehouse` | Warehouse as the catalog expects it: a name (Polaris, Lakekeeper) or a location (`s3://bucket/prefix/`). Empty for single-warehouse catalogs |
| `token` | Static bearer token (not refreshed) |
| `client_id`, `client_secret` | OAuth2 client-credentials flow |
| `oauth2_server_uri` | Token endpoint. Empty = the catalog's `<uri>/v1/oauth/tokens` |
| `scope` | OAuth2 scope, e.g. `PRINCIPAL_ROLE:ALL` |
| `sigv4` | Sign catalog requests with AWS SigV4 using the S3 credentials (Glue, S3 Tables) |
| `s3_endpoint` | S3-compatible endpoint **as this machine reaches it** (`http://127.0.0.1:9000`). Empty = AWS. `http://` turns TLS off |
| `s3_region` | Bucket region (default `us-east-1`) |
| `s3_access_key_id`, `s3_secret_access_key`, `s3_session_token` | Credentials for the data files |
| `s3_url_style` | `path` (MinIO, SeaweedFS) or `vhost` (AWS). Empty = `path` with an endpoint, else `vhost` |
| `s3_scope` | `s3://bucket/prefix` the credentials apply to. Empty = the warehouse bucket when `warehouse` is an S3 location; otherwise every S3 path |
| `access_delegation` | `none` = use the S3 settings above; `vended_credentials` = ask the catalog. Empty = `none` when `s3_endpoint` or `s3_access_key_id` is set, otherwise `vended_credentials` |
| `read_only` | Attach read-only |
| `purge_dropped_tables` | Ask the catalog to delete a dropped table's files (default `true`; full reloads re-create tables) |

Authentication is one of: nothing, `token`, `client_id` + `client_secret`, or `sigv4`.
`token`, `client_secret`, `s3_secret_access_key` and `s3_session_token` are secrets: the
UI, API and `platybus stores add` move them to `.env` and mask them everywhere.

**Use your own S3 settings, not the catalog's.** A catalog running in Docker often
advertises an internal storage endpoint (`http://s3:8333`) that the host cannot reach.
With `s3_endpoint` or `s3_access_key_id`, Platybus creates its own DuckDB secret (named
`platybus_store_<name>`, scoped to the warehouse bucket when that is an S3 location). When
delegation resolves to `none`, it attaches with `ACCESS_DELEGATION_MODE 'none'`, so the
advertised endpoint is ignored.

## Sandbox

`platybus stores add ice iceberg --sandbox` (or `"sandbox": true` in `POST .../stores`) points the store
at the local sandbox: SeaweedFS on `127.0.0.1:18333` and the reference REST catalog
(`apache/iceberg-rest-fixture:1.10.1`) on `127.0.0.1:18181`, warehouse
`s3://platybus/iceberg/`, no authentication. The catalog keeps its registry in a SQLite
file on the `iceberg-catalog` volume, so tables survive restarts and re-created containers
(verified); the data lives in the sandbox bucket. The fixture is a reference server — fine
for development, not for production.

## Apache Polaris

Verified with `apache/polaris:1.9.0` (in-memory metastore) over SeaweedFS
(`tests/integration/stores/test_iceberg_polaris.py`): a dedicated principal with only
`CATALOG_MANAGE_CONTENT` on the catalog connects with OAuth2 client credentials (and
with a static `token` obtained from it); the default template runs twice with atomic
rebuilds; a wrong secret is a redacted attach error.

```yaml
ice:
  type: iceberg
  uri: http://polaris:8181/api/catalog
  warehouse: my_catalog              # the Polaris catalog name
  client_id: ${POLARIS_CLIENT_ID}
  client_secret: ${POLARIS_CLIENT_SECRET}
  # scope: PRINCIPAL_ROLE:ALL        # the default
  s3_endpoint: http://127.0.0.1:9000
  s3_access_key_id: ${S3_KEY}
  s3_secret_access_key: ${S3_SECRET}
```

What a Polaris catalog needs for this:

- S3-compatible storage without STS: `storageConfigInfo` with `endpoint` (as clients
  reach it), `endpointInternal` (as Polaris reaches it), `pathStyleAccess: true` and
  `stsUnavailable: true`, plus S3 credentials in Polaris' environment
  (`AWS_ACCESS_KEY_ID`, ...). Platybus then uses its own `s3_*` settings for the data
  files (`access_delegation: none`).
- **Dropping tables with purge** (the default `purge_dropped_tables: true`) is refused
  with 403 "DROP_WITH_PURGE_ENABLED" unless the catalog has the property
  `polaris.config.drop-with-purge.enabled: "true"`. Either set it, or set
  `purge_dropped_tables: false` in `stores.yml` (dropped tables' files then stay in the
  bucket). Rebuilds do not drop tables, so this only affects explicit drops (and the
  DROP + RENAME fallback of SigV4 stores).
- Credential vending was not tested (it needs STS on the storage side).

## What works

Everything the ETL needs, on Iceberg as the primary store:

| Feature | On Iceberg |
|---|---|
| Seeds, `full` extracts, `table` models | A new table: `CREATE TABLE ... AS`. An existing one is replaced **atomically in one catalog commit** that keeps its snapshot history and applies schema changes ([Rebuilds](#rebuilds)). A failing query leaves the old table intact |
| `append`, `incremental` extracts and models | `INSERT INTO ... BY NAME` |
| `merge` extracts, incremental models with `unique_key` | `MERGE INTO` |
| `view` models | Built as tables (the run log says `table (iceberg stores have no views)`; see [Views](#views)) |
| Checks, `platybus sql`, SQL editor, catalog browser | Yes |
| Snapshots and time travel | Per table (Snapshots tab, `GET /api/projects/{id}/catalog/snapshots?table=raw.orders`), read with `FROM t AT (VERSION => <snapshot id>)` |
| Run history and watermarks | In a local DuckLake attached as `platybus_system` (`platybus_system.platybus_meta.runs`), not in Iceberg |

Un-qualified names resolve in the store: `raw.orders` is `ice.raw.orders`. Iceberg has no
default schema, so a bare table name means a table of `raw` (the first data schema).

## Rebuilds

Seeds, `full` extracts and `table` models rebuild their table on every run. DuckDB's
Iceberg extension has no atomic way to do that well, so Platybus measured the options
(DuckDB 1.5, 200k rows, `tests/integration/stores/test_iceberg.py`):

| Approach | Atomic | History | Cost |
|---|---|---|---|
| DROP + CREATE (or build aside, DROP + RENAME) | no: the table is missing between two catalog calls | starts over: a new table every run | ~0.45 s per rebuild |
| `BEGIN; DELETE FROM t; INSERT ...; COMMIT` in DuckDB | yes | kept | DuckDB only writes merge-on-read deletes: after 30 rebuilds a full scan read 31 data + 30 delete files and was **~100x slower** (0.03 s -> 2.9 s), with no way to compact |
| **one overwrite commit through pyiceberg (used)** | yes | kept | ~0.5 s per rebuild; the current snapshot holds only the new files |

So a new table is created by DuckDB (`CREATE TABLE ... AS`), and an existing one is
replaced through the same REST catalog with [pyiceberg](https://py.iceberg.apache.org)
(a dependency of the plugin): the query runs in DuckDB and is streamed as Arrow into one
catalog transaction that

1. evolves the schema if the query's columns changed: added and dropped columns, legal
   promotions (`int` -> `long`, `float` -> `double`, wider `decimal`), new column order;
   a column whose type changes otherwise (e.g. `varchar` -> `int`) is replaced;
2. removes the current data files (metadata only) and appends the new Parquet files;
3. commits all of it as **one** metadata update.

Readers (other connections, Spark, Trino) see the old table or the new one, never a
missing or half-written one; a failing query commits nothing. The table keeps its
identity and snapshot history: `AT (VERSION => ...)` reads any earlier version, with the
schema it had. Snapshot sequence per rebuild: `delete` + `append` (one commit).

pyiceberg talks to the catalog with the same settings as DuckDB: URI, warehouse, token
or OAuth2 client credentials (scope `PRINCIPAL_ROLE:ALL` unless `scope` is set), and the
store's own `s3_*` settings for the data files (or vended credentials when there are
none). With `sigv4` (AWS Glue, S3 Tables) pyiceberg would need boto3, so such stores
fall back to building the table aside and swapping it in with DROP + RENAME — not atomic,
and the history starts over.

## Views

`view` models are built as tables on Iceberg (the run log says
`table (iceberg stores have no views)`). Both ways to have real views were tried and
rejected, because neither gives a view the rest of the project can use:

- **Iceberg views** (the REST catalog's `/views` API, e.g. through pyiceberg): the catalog
  stores them, but DuckDB 1.5's `iceberg` extension neither lists nor reads them
  (`CREATE VIEW` is "not implemented"; a view created through the API is not found by
  `SELECT`). Downstream models, checks and the SQL editor could not query it, and the SQL
  text would only work in engines that understand DuckDB's dialect.
- **A DuckDB view next to the store** (in memory or in the local `platybus_system`
  catalog): queryable only inside this Platybus process, under a different catalog name
  than the store's (`raw.orders` resolves in the Iceberg store), invisible to the dbt
  worker and to every other engine, and lost or out of date when the project is moved.

A view model is therefore a table refreshed on every run. If a view is needed by other
engines, create it there (Spark, Trino) on top of the table.

## dbt

The dbt engine works on Iceberg (the default template and `jaffle-shop` run twice, with
tests, incremental models and `--full-refresh`; `test_dbt_iceberg.py`). dbt runs in its
own process and attaches the catalog with the same statements as Platybus; generated
macros adapt dbt-duckdb's materializations to what DuckDB can do on Iceberg
([dbt docs](../plugins/dbt.md#stores)):

| Materialization | On Iceberg with dbt |
|---|---|
| `view` | a table (`table (iceberg stores have no views)`) |
| `table` | DROP + CREATE in place: **not atomic** and the table's snapshot history restarts on every run (the atomic rebuild above needs the `sql` engine, it runs in Platybus itself) |
| `incremental` | `append` or `delete+insert` (with `unique_key`) in one transaction, as Iceberg commits on the same table; `merge` / `microbatch` strategies are rejected with a message |
| seeds | loaded by Platybus, so rebuilt atomically like with the `sql` engine |

dbt models are not rewritten: a column of a type Iceberg lacks (`SMALLINT`, `JSON`,
`UBIGINT`, ...) fails with "not a valid Iceberg Type" — cast it in the model.

## Limitations

- **No views** and no `CREATE OR REPLACE TABLE` in SQL (the SQL editor). ETL rebuilds
  do not need it, see [Rebuilds](#rebuilds).
- **Delete files stay.** DuckDB writes `MERGE`, `UPDATE` and `DELETE` as merge-on-read
  position-delete files and cannot compact them. A rebuild drops every data file but
  keeps those delete files referenced (they match no data file any more; pyiceberg cannot
  drop them). Tables that are merged into for a long time benefit from compaction by an
  engine that has it (Spark `rewrite_position_delete_files`, Trino `optimize`).
- **Snapshot versions are literals.** `AT (VERSION => 123)` works,
  `AT (VERSION => (SELECT ...))` does not. Snapshot ids are random 64-bit numbers: order
  snapshots by time (the API and UI do), not by id.
- **Types.** Iceberg has fewer types than DuckDB. ETL casts columns when it creates a
  table; inserting into an existing table casts implicitly:

  | DuckDB type | Stored as |
  |---|---|
  | `TINYINT`, `SMALLINT`, `UTINYINT`, `USMALLINT` | `INTEGER` |
  | `UINTEGER` | `BIGINT` |
  | `UBIGINT` | `DECIMAL(20,0)` |
  | `HUGEINT`, `UHUGEINT` | `DECIMAL(38,0)` |
  | `TIMESTAMP_S`, `TIMESTAMP_MS`, `TIMESTAMP_NS` | `TIMESTAMP` (microseconds) |
  | `JSON`, `INTERVAL`, `BIT`, `BIGNUM`, `ENUM`, `UNION`, `TIME WITH TIME ZONE` | `VARCHAR` |
  | fixed-size arrays `T[n]` | lists `T[]` |

  Hand-written `CREATE TABLE ... AS` in the SQL editor is not rewritten and fails with
  "Column type SMALLINT is not a valid Iceberg Type": cast in the query.
- **Row counts** are not shown in the catalog browser (the extension reports none).
- **Not verified here:** credential vending (`access_delegation: vended_credentials`;
  passed through to DuckDB and pyiceberg as is — it needs a catalog with STS-capable
  storage) and SigV4 (AWS Glue / S3 Tables; needs an AWS account). OAuth2 client
  credentials and static tokens are verified against Polaris.
- **One catalog, shared namespaces.** Schemas are the catalog's top-level namespaces, so
  two projects on the same catalog and warehouse see each other's `raw`, `staging`, ...
  The sandbox's reference REST server ignores the client's `warehouse` (it has one,
  configured on the server), so projects cannot be separated there by store settings;
  catalogs with several warehouses (Polaris, Lakekeeper) can give each project its own.
