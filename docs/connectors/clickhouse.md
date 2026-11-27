# ClickHouse connector

Schemes: `clickhouse://`, `clickhouses://` (TLS), `clickhouse+http://`, `clickhouse+https://` ·
strategy: *read* (`clickhouse-connect` over the HTTP interface) · plugin: `platybus-clickhouse`
(`pip install 'platybus[clickhouse]'`).

ClickHouse is a **source for pipeline extracts**: the query runs in ClickHouse and the
result is streamed to the lake as Arrow record batches (`FORMAT ArrowStream`), without
loading it into memory. Unlike PostgreSQL or MySQL it is **not attached to DuckDB**, so it
cannot be queried as `<name>.<database>.<table>` — see [Limitations](#limitations).

## URL

```
clickhouse://USER:${CH_PASSWORD}@HOST:8123/DATABASE?secure=true&compress=lz4
```

| Part / option | Description |
|---|---|
| `USER`, `${CH_PASSWORD}` | Credentials (user defaults to `default`). Keep the password in `.env` / the environment. |
| `HOST:PORT` | Server address. The port is the **HTTP interface**: 8123 by default, 8443 with TLS — not the native port 9000/9440. |
| `DATABASE` | Default database for unqualified table names (defaults to `default`). |
| `secure` | `true` / `false` — use HTTPS. Implied by `clickhouses://` and `clickhouse+https://`. |
| `verify` | `true` (default) / `false` — verify the server TLS certificate. |
| `ca_cert` | Path to a CA bundle (PEM) for a private CA. |
| `client_cert`, `client_cert_key` | Paths to a client certificate and key (mutual TLS). |
| `server_host_name` | Host name expected in the certificate when connecting by IP or through a proxy. |
| `connect_timeout` | Seconds to establish the connection (default 10). |
| `send_receive_timeout` | Seconds of read/write inactivity before a query fails (default 300). |
| `compress` | `true` (default, negotiated), `false`, or `lz4` / `zstd` / `gzip` / `br` / `deflate`. |

Unknown options are rejected. `platybus connect test` uses short timeouts (5 s to connect)
regardless of the URL and reports the server version and current database.

## Example

```yaml
# connections.yml
events: clickhouse://reader:${CH_PASSWORD}@ch.internal:8123/shop
cloud: clickhouses://reader:${CH_CLOUD_PASSWORD}@abc123.eu-central-1.aws.clickhouse.cloud/default
```

```bash
platybus connect add events 'clickhouse://reader:${CH_PASSWORD}@ch.internal:8123/shop'
platybus connect test events
```

In the web UI the "add connection" form asks for host, HTTP port, database, user,
password (stored in `.env` as `<NAME>_PASSWORD`) and TLS; the Connections page lists the
source tables (`GET /api/connections/<name>/objects`, names are `database.table`, system
databases are hidden).

## Reading in pipelines

```yaml
# pipelines/clickhouse.yml
name: clickhouse
extract:
  - from: events
    table: orders                 # `shop`.`orders` (URL database); or analytics.daily
    into: raw.orders
    mode: full
  - from: events
    query: |                      # ClickHouse SQL, runs remotely
      select id, user_id, status, amount, updated_at
      from shop.events
      where event_date >= today() - 30
    into: raw.events
    mode: incremental
    cursor: updated_at
    options:                      # ClickHouse query settings for this extract
      max_execution_time: 600
```

- `table: db.table` (or `table` in the URL database) is quoted with backticks.
- `query:` is a single ClickHouse `SELECT` (no trailing `FORMAT` / `SETTINGS` clause — use
  `options:` for settings). Platybus first runs `DESCRIBE (<query>)` to learn the columns.
- The incremental cursor is pushed down to ClickHouse by wrapping the query:
  ``SELECT * FROM (<query>) AS platybus_src WHERE `updated_at` > <watermark>``.
  The watermark literal matches the column type: timestamps become
  `toDateTime('…', 'UTC')` / `toDateTime64('…', scale, 'UTC')` (an instant, independent of
  the column or server time zone), integers and floats are rendered bare, anything else is
  an escaped string that ClickHouse converts to the column type (decimals, UUIDs, enums,
  dates). The cursor column must be one of the query's result columns.

## Sandbox

The plugin adds a `clickhouse` service to the [sandbox](../sandbox.md)
(`clickhouse/clickhouse-server:25.8`, HTTP on `127.0.0.1:18123`, user `platybus`,
password `platybus-sandbox`) with a seeded table `analytics.events` (5000 rows). The
connector's sandbox preset points at it:

```bash
platybus sandbox up clickhouse
platybus connect add events 'clickhouse://platybus:platybus-sandbox@127.0.0.1:18123/analytics'
```

## Type mapping

ClickHouse serializes the result to Arrow. Types it cannot serialize, or serializes in a
shape DuckDB would misread, are `CAST` on the server before export (also inside
`Nullable`, `Array`, `Map`, `Tuple`, `Nested`, `LowCardinality`):

| ClickHouse | Sent as | Lake (DuckDB) type |
|---|---|---|
| `Int8`…`Int64`, `UInt8`…`UInt64`, `Float32/64`, `Bool` | as is | `TINYINT`…`UBIGINT`, `FLOAT`/`DOUBLE`, `BOOLEAN` |
| `String`, `LowCardinality(String)` | as is | `VARCHAR` |
| `FixedString(N)` | as is | `BLOB` (zero-padded) |
| `Nullable(T)` | as is | `T` with NULLs |
| `Date` | `Date32` | `DATE` |
| `Date32` | as is | `DATE` |
| `DateTime[('tz')]` | `DateTime64(0[, 'tz'])` | `TIMESTAMP WITH TIME ZONE` |
| `DateTime64(p[, 'tz'])` | as is | `TIMESTAMP WITH TIME ZONE` (microseconds; `p` > 6 is truncated) |
| `Decimal(P ≤ 38, S)` | as is | `DECIMAL(P,S)` |
| `Decimal(P > 38, S)` | `String` | `VARCHAR` |
| `UUID`, `IPv4`, `IPv6` | `String` | `VARCHAR` |
| `Enum8`, `Enum16` | `String` (the label) | `VARCHAR` |
| `Int128`, `UInt128`, `Int256`, `UInt256` | `String` | `VARCHAR` (cast to `HUGEINT` in a model if it fits) |
| `JSON`, `Object`, `Variant`, `Dynamic` | `String` (JSON text) | `VARCHAR` |
| `Time`, `Time64` | `String` | `VARCHAR` |
| `Interval*` | `Int64` (number of units) | `BIGINT` |
| `Array(T)` | element mapped | `T[]` |
| `Map(K, V)` | key/value mapped | `MAP(K, V)` |
| `Tuple(a T, …)`, `Nested(…)` | elements mapped | `STRUCT(a T, …)` (unnamed elements are `"1"`, `"2"`, …), `STRUCT(…)[]` |
| `SimpleAggregateFunction(f, T)` | `T` mapped | as `T` |
| `NULL` literal (`Nullable(Nothing)`) | `Nullable(String)` | `VARCHAR` |

All timestamps are instants: a `DateTime` without a time zone is interpreted in the server
time zone, and the lake stores UTC. Not supported: `AggregateFunction` states (finalize them
in the query, e.g. `finalizeAggregation(col)` or `-Merge` combinators) and any other type
ClickHouse refuses to write as Arrow — cast it in `query:`.

## Limitations

- **Not a catalog.** `platybus sql "select * from events.shop.orders"`, models and
  dashboards cannot read ClickHouse directly; the query fails with an explanation. Load
  the data with an extract and query the lake table. (For the same reason a lake schema
  should not be named exactly like a ClickHouse connection.)
- Read-only: there is no way to write to ClickHouse.
- HTTP interface only (ports 8123 / 8443); the native TCP protocol is not used.
- One extract = one HTTP query. Long extracts need a matching `send_receive_timeout` and,
  on the server side, `max_execution_time`.
- A `DateTime64` cursor with more than microsecond precision is stored truncated to
  microseconds, so the boundary row is re-read on the next run; Platybus filters it out
  before loading, no duplicates appear.
- On servers where `output_format_arrow_string_as_string` is off and the user may not
  change settings (`readonly = 1`), `String` columns arrive as `BLOB`.
- Requires the `clickhouse-connect` package; without it the connection reports
  `pip install 'platybus[clickhouse]'`.
