# MySQL / MariaDB connector

Schemes: `mysql://`, `mariadb://` · strategy: *attach* (DuckDB `mysql` extension).

Attached **read-only** under the connection name. MySQL databases appear as schemas:
`<name>.<database>.<table>`.

## URL

```
mysql://USER:${MYSQL_PASSWORD}@HOST:3306/DBNAME?ssl_mode=required
```

| Part / option | Description |
|---|---|
| `USER`, `${MYSQL_PASSWORD}` | Credentials (keep the password in `.env`). |
| `HOST:PORT` | Server address (port defaults to 3306). |
| `DBNAME` | Default database (required); also the default schema for `table:` reads. |
| `ssl_mode`, `ssl_ca`, `ssl_capath`, `ssl_cert`, `ssl_key`, `ssl_cipher`, `ssl_crl`, `ssl_crlpath` | TLS options of the MySQL client. |
| `socket` | Unix socket path. |

Option values must not contain spaces. Credentials are stored in a DuckDB secret.

## Example

```yaml
# connections.yml
crm: mysql://reader:${MYSQL_PASSWORD}@crm.local:3306/crm
```

```bash
platybus connect add crm 'mysql://reader:${MYSQL_PASSWORD}@crm.local:3306/crm'
platybus sql "select count(*) from crm.crm.customers"
```

## Reading in pipelines

- `table: customers` → `select * from "crm"."crm"."customers"`.
- `query:` runs **in MySQL** via `mysql_query()`; the cursor filter is pushed down with
  backtick-quoted column names and MySQL-escaped literals.

## Limitations

- Read-only. MySQL-specific types (e.g. `SET`, spatial types) are converted by the DuckDB
  extension and may arrive as `VARCHAR`/`BLOB`.
