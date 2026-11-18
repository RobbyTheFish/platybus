# Apache Iceberg store

Type: `iceberg` · kind: lakehouse · plugin: `platybus-iceberg`
(`pip install 'platybus[iceberg]'`) · transform engines: `sql`.

Tables are [Apache Iceberg](https://iceberg.apache.org) tables: Parquet data files in an
object store, registered in an **Iceberg REST catalog** (Apache Polaris, Lakekeeper,
Nessie, Gravitino, AWS Glue / S3 Tables, the reference REST server, ...). Spark, Trino,
Flink, Snowflake and others read the same tables. DuckDB's `iceberg` extension attaches
the catalog and reads and writes the tables natively; Platybus builds the `ATTACH` and
adapts ETL to what the extension supports.

Verified with DuckDB 1.5 against `apache/iceberg-rest-fixture` 1.10.1 over SeaweedFS
(`tests/integration/stores/test_iceberg.py`).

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
| `s3_scope` | `s3://bucket/prefix` the credentials apply to. Empty = the warehouse bucket |
| `access_delegation` | `none` = use the S3 settings above; `vended_credentials` = ask the catalog. Empty = `none` when any S3 setting is given, otherwise `vended_credentials` |
| `read_only` | Attach read-only |
| `purge_dropped_tables` | Ask the catalog to delete a dropped table's files (default `true`; full reloads re-create tables) |

Authentication is one of: nothing, `token`, `client_id` + `client_secret`, or `sigv4`.
`token`, `client_secret`, `s3_secret_access_key` and `s3_session_token` are secrets: the
UI, API and `platybus stores add` move them to `.env` and mask them everywhere.

**Use your own S3 settings, not the catalog's.** A catalog running in Docker often
advertises an internal storage endpoint (`http://s3:8333`) that the host cannot reach.
With any `s3_*` setting Platybus creates its own DuckDB secret (named
`platybus_store_<name>`, scoped to the warehouse bucket) and attaches with
`ACCESS_DELEGATION_MODE 'none'`, so the advertised endpoint is ignored.

## Sandbox

`platybus stores add ice iceberg --sandbox` (or `"sandbox": true` in `POST .../stores`) points the store
at the local sandbox: SeaweedFS on `127.0.0.1:18333` and the reference REST catalog
(`apache/iceberg-rest-fixture:1.10.1`) on `127.0.0.1:18181`, warehouse
`s3://platybus/iceberg/`, no authentication. The catalog keeps its registry in a SQLite
file on the `iceberg-catalog` volume, so tables survive restarts and re-created containers
(verified); the data lives in the sandbox bucket. The fixture is a reference server — fine
for development, not for production.

## What works

Everything the ETL needs, on Iceberg as the primary store:

| Feature | On Iceberg |
|---|---|
| Seeds, `full` extracts, `table` models | Built under a temporary name, then swapped in (DROP + RENAME). A failing query leaves the old table intact |
| `append`, `incremental` extracts and models | `INSERT INTO ... BY NAME` |
| `merge` extracts, incremental models with `unique_key` | `MERGE INTO` |
| `view` models | Built as tables (the run log says `table (iceberg stores have no views)`) |
| Checks, `platybus sql`, SQL editor, catalog browser | Yes |
| Snapshots and time travel | Per table (Snapshots tab, `GET /api/projects/{id}/catalog/snapshots?table=raw.orders`), read with `FROM t AT (VERSION => <snapshot id>)` |
| Run history and watermarks | In a local DuckLake attached as `platybus_system` (`platybus_system.platybus_meta.runs`), not in Iceberg |

Un-qualified names resolve in the store: `raw.orders` is `ice.raw.orders`. Iceberg has no
default schema, so a bare table name means a table of `raw` (the first data schema).

## Limitations

- **No dbt.** The dbt engine cannot target Iceberg through DuckDB; use the `sql` engine.
- **No views**, no `CREATE OR REPLACE TABLE`. Rebuilt tables (seeds, `full` extracts,
  `table` models) are new Iceberg tables: their **snapshot history starts over** on every
  rebuild, and the swap is not atomic (the table is missing for the time of two catalog
  calls). Time travel is useful on tables that are appended to or merged into.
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
- **Credential vending** (`access_delegation: vended_credentials`) and SigV4 are passed
  through to DuckDB as is; they were not tested against a real Polaris / Glue here.
