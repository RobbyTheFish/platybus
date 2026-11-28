# Design: Snowflake and Databricks connectors

Status: **proposed**, not implemented. Tracked in [PLAN.md](../PLAN.md) (M8.2) and the
README roadmap.

Goal: load data from Snowflake and Databricks into a Platybus project with the usual
ingestion jobs (`full`, `append`, `incremental`, `merge`), configured by URL or a form in
the UI, the same way as ClickHouse today.

Out of scope for the first version: querying them live from `platybus sql` (as a DuckDB
catalog), writing to them (as a store), and Delta/Iceberg zero-copy reads — see
[Later](#later).

## 1. Strategy: *read*, like ClickHouse

DuckDB has no core extension that attaches Snowflake or a Databricks SQL warehouse, and
Platybus does not rely on community extensions for connectors that must install the same
way on Windows, macOS and Linux (the reasoning of the ClickHouse connector). So both
connectors use the *read* strategy
([`platybus-clickhouse`](https://github.com/RobbyTheFish/platybus/tree/main/plugins/platybus-clickhouse)
is the template):

1. the query runs **in the warehouse**;
2. the cursor of an `incremental` job is pushed down as a bound parameter;
3. the result comes back as **Arrow record batches**, which the ETL runner registers in
   DuckDB and writes into the target store without materializing rows in Python;
4. `attaches_catalog = True` with an `attach()` that raises an actionable error
   ("load it with an ingestion job first"), so `select * from sf.db.schema.t` does not end
   in DuckDB's generic "catalog does not exist".

Both vendors' Python drivers already return Arrow natively, so there is no row-by-row
conversion anywhere.

| | Snowflake | Databricks |
|---|---|---|
| Plugin | `platybus-snowflake` | `platybus-databricks` |
| Driver | `snowflake-connector-python` | `databricks-sql-connector` (+ `databricks-sdk` for OAuth and metadata) |
| Arrow fetch | `cursor.fetch_arrow_batches()` | `cursor.fetchmany_arrow(n)` (Cloud Fetch for large results) |
| Bound parameters | `paramstyle="qmark"` (server-side binding) | native named parameters `:name` |
| Extra | `platybus[snowflake]` | `platybus[databricks]` |

Neither goes into `platybus[standard]` (heavy dependencies, cloud-only). Before adding
them to `platybus[all]`, check that their `pyarrow` constraints are compatible with ours
(`pyarrow>=18`) and how much they add to the Docker image.

## 2. URLs and authentication

The URL formats follow the vendors' SQLAlchemy dialects, so people can paste what they
already have. Secrets only as `${ENV}` references; forms put them in `.env`.

### Snowflake

```yaml
# connections.yml
sf: "snowflake://${SF_USER}:${SF_PAT}@myorg-myaccount/ANALYTICS/PUBLIC?warehouse=LOAD_WH&role=LOADER"
sf_keypair: "snowflake://loader@myorg-myaccount/ANALYTICS?warehouse=LOAD_WH&authenticator=SNOWFLAKE_JWT&private_key_file=/run/secrets/sf_key.p8&private_key_file_pwd=${SF_KEY_PASSPHRASE}"
```

- Host = account identifier (`orgname-accountname`, or a legacy locator with region);
  path = `database[/schema]`.
- Options: `warehouse`, `role`, `authenticator` (`SNOWFLAKE_JWT` key-pair,
  `PROGRAMMATIC_ACCESS_TOKEN`, `OAUTH` with `token`), `private_key_file`,
  `private_key_file_pwd`, `login_timeout`, `network_timeout`, `query_tag` (default
  `platybus`).
- Password-only sign-in is being phased out by Snowflake (MFA for people, no passwords for
  service users), so the docs and the form lead with **key-pair** and **programmatic
  access tokens**; a plain password still works where the account allows it.
  Browser-based SSO (`externalbrowser`) is rejected: the server runs unattended.

### Databricks

```yaml
dbx: "databricks://token:${DATABRICKS_TOKEN}@dbc-1234.cloud.databricks.com?http_path=/sql/1.0/warehouses/abc123&catalog=main&schema=sales"
dbx_sp: "databricks://${DATABRICKS_CLIENT_ID}:${DATABRICKS_CLIENT_SECRET}@dbc-1234.cloud.databricks.com?auth=oauth-m2m&http_path=/sql/1.0/warehouses/abc123&catalog=main"
```

- Host = workspace host; `http_path` = SQL warehouse (or cluster) HTTP path, required.
- Options: `auth` (`pat` by default with user `token`, `oauth-m2m` for a service
  principal), `catalog`, `schema`, `socket_timeout`, `use_cloud_fetch` (default true).
- OAuth M2M goes through `databricks-sdk`'s credentials provider (token refresh included).
  Browser OAuth (U2M) is rejected, like Snowflake SSO.

Both connectors call `url.require_known_options(...)`, so a typo in an option is a
config error, not a silent default.

## 3. What the connector does around the user's query

Same three steps as ClickHouse:

1. **Describe** the result: Snowflake `DESCRIBE RESULT` after a `LIMIT 0` run (or
   `cursor.describe()`), Databricks `cursor.description` from a `LIMIT 0` query. This gives
   column names and warehouse types without scanning data.
2. **Cursor pushdown**: `SELECT * FROM (<query>) AS q WHERE <col> > ?` with the watermark
   bound as a parameter, never formatted into SQL. `table:` jobs become
   `SELECT * FROM <quoted three-part name>`.
3. **Type-safe projection**: an outer `SELECT` that casts the types that do not come
   through Arrow in a shape DuckDB and every store can hold.

| Source type | Arrives as | Rule |
|---|---|---|
| Snowflake `NUMBER(p,0)`, p ≤ 18 | int64 | keep |
| Snowflake `NUMBER(p,s)` | decimal128 | keep (`numeric(38,0)` on PostgreSQL stores via the existing cast layer) |
| Snowflake `TIMESTAMP_TZ` / `_LTZ` | timestamp with tz | session `TIMEZONE = 'UTC'`, stored as `timestamptz` |
| Snowflake `VARIANT`, `OBJECT`, `ARRAY` | JSON text | keep as `VARCHAR` (JSON); documented |
| Snowflake `GEOGRAPHY`, `GEOMETRY` | GeoJSON text | `VARCHAR` |
| Snowflake `VECTOR` | — | `CAST(... AS ARRAY)` → JSON text |
| Databricks `STRUCT`, `ARRAY`, `MAP` | Arrow nested types | keep (DuckDB `STRUCT`/`LIST`/`MAP`; the PostgreSQL store already serializes them) |
| Databricks `VARIANT`, `INTERVAL` | — | `CAST(... AS STRING)` |
| Databricks `TIMESTAMP` / `TIMESTAMP_NTZ` | timestamp UTC / naive | keep |

**Identifier case.** Snowflake folds unquoted names to upper case (`ORDER_ID`). By default
the Snowflake connector lower-cases result columns that are plain upper-case identifiers
(`ORDER_ID` → `order_id`) and keeps mixed-case or quoted names as they are; the URL option
`lowercase=false` turns this off. Cursor and key columns in a job are matched
case-insensitively. Databricks names are already case-insensitive lower case.

## 4. Cost and safety

Both warehouses bill while a compute warehouse runs, and a query resumes a suspended one.
So:

- **`test()` never starts compute.** Snowflake: log in and run `SELECT CURRENT_VERSION()`,
  which needs no warehouse, then check with `SHOW WAREHOUSES LIKE ...` that the configured
  warehouse exists and the role can use it. Databricks: authenticate and read the
  warehouse with the REST API (`GET /api/2.0/sql/warehouses/{id}`), reporting its state
  (`STOPPED` is fine) without starting it.
- **Browsing never starts compute.** `list_objects()` uses metadata: Snowflake
  `SHOW TERSE TABLES/VIEWS IN DATABASE` (no warehouse needed), Databricks the Unity
  Catalog API (`tables.list` through `databricks-sdk`). Capped at 10,000 objects like the
  other connectors.
- Every session sets a statement timeout and a `query_tag` (Snowflake) or a user-agent
  entry (Databricks) of `platybus`, so the spend is visible in the warehouse's query
  history.
- The docs recommend a dedicated small warehouse, a read-only role / service principal
  with `SELECT` on the sources only.
- Errors and logs go through `mask()`; driver exceptions are wrapped with
  `driver_error()` so tokens in a message never leak.

## 5. UI, CLI, docs

- `ConnectorSpec` with form fields: account / workspace host, database and schema (or
  catalog and schema), warehouse / HTTP path, role, auth method (select) and the secret
  fields for it (token, private key path + passphrase, client id + secret). The URL is built
  by `plugins/forms.py` like every other connector.
- No sandbox preset: there is no local emulator. The Ingestion page shows a hint that the
  source is a cloud service.
- `docs/connectors/snowflake.md` and `docs/connectors/databricks.md`: URL format, auth
  methods with the minimal grants, types table, cost notes, limitations; README connector
  list and `docs/connectors/README.md` updated.
- The assistant gets nothing new: once data is loaded it is just tables.

## 6. Tests

No containers exist for either service, so the test plan differs from other connectors:

| Level | Snowflake | Databricks |
|---|---|---|
| Unit | URL parsing, options, auth modes, masking, SQL building (pushdown, casts, quoting), case folding | same |
| Driver-level | [`fakesnow`](https://github.com/tekumara/fakesnow) (Snowflake connector on DuckDB) for connect / query / Arrow fetch if it supports Arrow batches; otherwise a fake cursor returning recorded Arrow tables | a fake `databricks.sql` connection returning recorded Arrow tables and descriptions |
| ETL | `full` and `incremental` extract into DuckLake through the fakes, watermark committed | same |
| Live (`-m live`, manual) | against a real account from `PLATYBUS_TEST_SNOWFLAKE_URL` | `PLATYBUS_TEST_DATABRICKS_URL` |

Live tests are skipped unless the variable is set, and run from a manual workflow with
repository secrets — never on every push.

## 7. Work breakdown

1. `platybus-snowflake`: package, `SnowflakeConnector`, query building, types, auth,
   `test()`/`list_objects()` without compute, unit and fake-driver tests, docs. ~3–4 days.
2. `platybus-databricks`: the same, plus the `databricks-sdk` metadata and OAuth paths.
   ~3–4 days.
3. Shared: if the two (and ClickHouse) end up with the same describe → pushdown → cast
   pipeline, extract it into `platybus.connectors.remote` (a `RemoteQueryConnector` base)
   in the same change, so new warehouse connectors (BigQuery, Redshift) only implement the
   dialect bits.
4. Live verification on trial accounts, then tick the item in PLAN.md.

## Later

- **Databricks zero-copy**: DuckDB's `delta` and Unity Catalog extensions can read Delta
  tables straight from cloud storage with credentials vended by Unity Catalog — no SQL
  warehouse running at all, and the connection becomes a real `attach` catalog. Worth it
  once those extensions are stable on all three OSes.
- **Snowflake Iceberg tables**: tables Snowflake manages as Iceberg are readable through
  its Iceberg REST catalog (Horizon / Open Catalog) with the existing `iceberg` plugin, also
  without warehouse compute.
- **Writing** to Snowflake or Databricks (as a store or a reverse-ETL target) is a
  separate design.
