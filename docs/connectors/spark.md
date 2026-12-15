# Apache Spark connector

Scheme: `sc://` (Spark Connect) · strategy: *read* · plugin: `platybus-spark`
(`pip install 'platybus[spark]'`).

Spark is a **source for ingestion jobs**: the query runs in Spark and the connector returns
Arrow record batches through a `RecordBatchReader` without collecting the whole result in the
Python client. The ETL runner then materializes the result in a connection-local DuckDB
temporary table before writing the project's store, so end-to-end memory is **not** bounded by
one Arrow batch. Platybus uses the thin `pyspark-client`: no JVM and no cluster configuration
on the Platybus side. Spark is **not attached to DuckDB**, so it cannot be queried as
`<name>.<database>.<table>` — see [Limitations](#limitations).

Any cluster that runs the Spark Connect server works: standalone, Kubernetes, YARN, EMR,
Dataproc. Tested with Spark 4.3; Spark Connect servers from 4.0 on are supported.

## Starting a Spark Connect server

On a cluster node with Spark 4:

```bash
$SPARK_HOME/sbin/start-connect-server.sh   # listens on 15002
```

Spark 3.4–3.5 need the Connect plugin: `start-connect-server.sh --packages
org.apache.spark:spark-connect_2.12:<version>`. Databricks has its own connector design
(SQL warehouses), see the [roadmap](../PLAN.md).

## URL

The Spark Connect connection string, with options after `;` or in the query string:

```
sc://HOST:15002/;use_ssl=true;token=${SPARK_TOKEN}
sc://HOST:15002?catalog=spark_catalog&database=sales
```

| Part / option | Description |
|---|---|
| `HOST:PORT` | Spark Connect server (port 15002 by default). Not the master URL `spark://host:7077` — that is rejected with a hint. |
| `database` | Default database for unqualified table names. |
| `catalog` | Default catalog (an Iceberg, Delta or Unity catalog configured in Spark). |
| `use_ssl` | `true` / `false` — connect over TLS. Implied when `token` is set (except to `localhost`). |
| `token` | Bearer token sent with every call; keep it in `.env`. |
| `user_id` | User id reported to the server (shown in the Spark UI). |
| `session_conf.spark.*` | Spark SQL confs for the session, e.g. `session_conf.spark.sql.ansi.enabled=true`. |

The open-source Connect server has no authentication of its own: put it behind TLS and a
token-checking proxy, or rely on your platform (EMR, Dataproc, a Kubernetes ingress). The
session always runs with `spark.sql.session.timeZone = UTC`.

## Example

```yaml
# connections.yml
spark: "sc://spark-connect.internal:15002/;use_ssl=true;token=${SPARK_TOKEN}?database=sales"
```

```yaml
# pipelines/spark_orders.yml
name: spark_orders
schedule: "*/30 * * * *"
extract:
  - from: spark
    table: orders                  # database.table or catalog.database.table also work
    into: raw.orders
    mode: incremental
    cursor: updated_at
    key: order_id
  - from: spark
    query: >
      select customer_id, count(*) as orders, sum(amount) as revenue
      from sales.orders group by customer_id
    into: raw.customer_totals
    mode: full
    options:
      spark.sql.shuffle.partitions: 64   # Spark SQL confs for this read
```

- `table:` reads a table or view; `query:` runs Spark SQL.
- `incremental` pushes the cursor down: `WHERE cursor > CAST(:platybus_cursor AS <type>)`
  with the watermark **bound as a parameter**, never formatted into SQL. Timestamps are
  compared as UTC instants.
- `options` are set as Spark SQL confs for the read (names must start with `spark.`).

## Types

| Spark type | In the store |
|---|---|
| numbers, `DECIMAL`, `STRING`, `BINARY`, `BOOLEAN`, `DATE` | the same type |
| `TIMESTAMP` | `TIMESTAMP WITH TIME ZONE` (UTC) |
| `TIMESTAMP_NTZ` | `TIMESTAMP` |
| `ARRAY`, `MAP`, `STRUCT` | `LIST`, `MAP`, `STRUCT` (on a PostgreSQL store: serialized as the store does) |
| `VARIANT`, and nested types containing one | JSON text (`to_json` in Spark) |
| intervals, `NULL`-typed columns, types unknown to Platybus | `VARCHAR` (`CAST AS STRING` in Spark) |

## Checking and browsing

`platybus connect test` opens a session and reads the Spark version and the current
catalog and database — no Spark job runs. The Sources page (and
`GET /api/connections/<name>/objects`) lists `database.table` names of the current catalog
with `SHOW DATABASES` / `SHOW TABLES`, also without a job.

## Sandbox

`platybus sandbox up spark` starts `apache/spark:4.3.0` as a Spark Connect server on
`127.0.0.1:18002` with a `demo.orders` table (5000 rows, nested `shipping` and `items`
columns). The connector's **Use sandbox** preset points at it:

```
sc://127.0.0.1:18002?database=demo
```

## Limitations

- Not attached to DuckDB: `select * from spark.sales.orders` in the SQL editor fails with an
  explanation. Load the data with an ingestion job and query the store table.
- Only Spark Connect: clusters without a Connect server (older Spark, a Thrift server or
  Kyuubi only) are not supported yet.
- A running read is not cancelled in Spark when a Platybus run is cancelled; the Spark job
  finishes on its own.
