# PostgreSQL connector

Schemes: `postgres://`, `postgresql://` · strategy: *attach* (DuckDB `postgres` extension).

The database is attached **read-only** under the connection name, so its tables are
queryable as `<name>.<schema>.<table>` in `platybus sql`, models and dashboards.

## URL

```
postgres://USER:${PG_PASSWORD}@HOST:5432/DBNAME?sslmode=require
```

| Part / option | Description |
|---|---|
| `USER`, `${PG_PASSWORD}` | Credentials. Keep the password in `.env` / the environment. |
| `HOST:PORT` | Server address (port defaults to 5432). |
| `DBNAME` | Database (required). |
| `schema` | Attach only this schema (also the default for `table:` reads without a schema). |
| `sslmode`, `sslrootcert`, `sslcert`, `sslkey`, `sslcrl` | libpq TLS options. |
| `connect_timeout` | Seconds (default 10). |
| `application_name`, `options`, `target_session_attrs`, `keepalives`, `keepalives_idle`, `gssencmode` | Passed to libpq as-is. |

Unknown options are rejected. Credentials are stored in a DuckDB secret, never in the
`ATTACH` string (which is visible in `duckdb_databases()`).

## Example

```yaml
# connections.yml
shop: postgres://analyst:${PG_PASSWORD}@db.local:5432/shop?sslmode=require
```

```bash
platybus connect add shop 'postgres://analyst:${PG_PASSWORD}@db.local:5432/shop'
platybus connect test shop
platybus sql "select status, count(*) from shop.public.orders group by 1"
platybus sql "select * from postgres_query('shop', 'select now()')"   # runs remotely
```

## Reading in pipelines

- `table: public.orders` → `select * from "shop"."public"."orders"` (DuckDB pushes filters down).
- `query: select ... from public.orders` → runs **in PostgreSQL** via `postgres_query()`;
  the incremental cursor is pushed down by wrapping it:
  `select * from (<query>) where "updated_at" > '<watermark>'`.

## Limitations

- Read-only: writes to the attached database are rejected.
- The attachment happens lazily on first reference, per server process. After editing
  the URL, the next query re-attaches with the new URL.
- Cursor values are rendered as SQL literals; timezone-aware timestamps are converted to UTC.
