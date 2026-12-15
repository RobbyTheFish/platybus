# Design: Apache Spark connector

Status: **implemented** in `platybus-spark` (M8.3 in [PLAN.md](../PLAN.md)); user docs:
[connectors/spark.md](../connectors/spark.md). Where the implementation differs from this
design, it is noted. Builds on the warehouse connector design
([warehouse-connectors.md](warehouse-connectors.md)); only what differs for Spark is
described here.

Goal: load tables and query results from an Apache Spark cluster — its Hive metastore,
Delta or Iceberg catalogs — into a Platybus project with the usual ingestion jobs, and offer
a local Spark in the sandbox to try it.

Databricks is not covered here: it has its own connector through SQL warehouses.

## 1. How to talk to Spark: Spark Connect

| Option | Verdict |
|---|---|
| **Spark Connect** (gRPC, Spark ≥ 3.4, the default client API in Spark 4) | **Chosen.** A thin Python client (`pyspark-client`, no JVM on the Platybus side), results come back as Arrow batches, parameterized SQL, works with any cluster that runs the Connect server (standalone, Kubernetes, YARN, EMR, Dataproc) |
| Spark Thrift Server / Kyuubi (HiveServer2 protocol) | Second, later: covers older clusters, but the Python drivers (PyHive, impyla) are row-based and slow |
| Spark JDBC from DuckDB | Not possible: DuckDB has no JDBC bridge |
| `pyspark` with a local JVM in the Platybus process | Rejected: a JVM and ~300 MB of jars inside the server, cluster config on the Platybus host |

So the connector uses the *read* strategy, like ClickHouse and the warehouse connectors:
the query runs in Spark, the result comes back as Arrow, the cursor is pushed down, and
`platybus sql` gets an actionable error instead of a missing catalog.

Plugin `platybus-spark`, extra `platybus[spark]`, dependency `pyspark-client` (Spark 4's
Connect-only client: no JVM; it brings pandas, numpy and grpcio). Tested against Spark 4.3
servers. In `platybus[all]`, not in `platybus[standard]`.

## 2. URL and authentication

Spark Connect has its own connection string, `sc://host:port/;key=value;...`. The
connector accepts it as is and also the usual query-string form, so the form builder can
produce it:

```yaml
# connections.yml
spark: "sc://spark-connect.internal:15002/;use_ssl=true;token=${SPARK_TOKEN}"
spark_q: "sc://spark-connect.internal:15002?catalog=spark_catalog&database=sales&user_id=platybus"
```

- Host and port (default `15002`) of the Connect server.
- Options: `use_ssl`, `token` (Bearer token, sent only over TLS), `user_id`,
  `catalog`, `database` (defaults for unqualified names), `session_conf.*` (extra Spark
  SQL confs for the session, e.g. `session_conf.spark.sql.ansi.enabled=true`).
- The Connect server has no built-in user auth; real deployments put it behind TLS and a
  token-checking proxy or rely on the platform (EMR, Dataproc, Kubernetes ingress). The
  docs say this plainly and the form marks `token` as a secret.

`spark://host:7077` (a standalone master URL) is rejected with a hint to use the Connect
server's `sc://` address: it is a common mix-up.

## 3. Queries, cursor, types

- `table:` jobs read `<catalog>.<database>.<table>` (Spark three-part names, backtick
  quoting); `query:` jobs run Spark SQL.
- **Describe** without running: `spark.sql(query).schema` resolves the plan on the
  server without executing it.
- **Cursor pushdown** with Spark's parameterized SQL:
  `spark.sql("SELECT * FROM (<query>) q WHERE <col> > :cursor", args={"cursor": value})`.
- **Session settings**: `spark.sql.session.timeZone=UTC` so timestamps arrive in UTC.
- **Types**:

| Spark type | Rule |
|---|---|
| `DECIMAL`, `TIMESTAMP`, `TIMESTAMP_NTZ`, `DATE`, `BINARY` | keep (Arrow-native) |
| `STRUCT`, `ARRAY`, `MAP` | keep as Arrow nested types (DuckDB `STRUCT`/`LIST`/`MAP`; the PostgreSQL store already serializes them) |
| `VARIANT` (Spark 4) | `to_json(...)` → `VARCHAR` |
| `INTERVAL` types, `CALENDAR_INTERVAL` | `CAST(... AS STRING)` |
| `CHAR(n)` / `VARCHAR(n)` | `STRING` |

Column names are case-insensitive in Spark and come back as written; the target store gets
them unchanged.

## 4. Moving the data

*Planned:* two transfer modes — Arrow over Connect with a size guard, and Parquet staging in
object storage for large results — because `DataFrame.toArrow()` collects the whole result
in client memory.

*Implemented:* the client's streaming fetch (`to_table_as_iterator`, the API
`DataFrame.toLocalIterator()` is built on) exposes each Arrow batch as the server sends it,
and the connector returns a `RecordBatchReader` without calling whole-result `toArrow()` in
the main path. The ETL runner then materializes the result in a connection-local DuckDB
temporary table before writing the target, so end-to-end memory is **not** bounded by one
Arrow batch. The planned Parquet staging mode was not implemented. If a future client drops
the streaming method, the connector falls back to whole-result `toArrow()`.

## 5. Test, browse, cost

- `test()`: open a session and read `spark.version`; no job is started. Reports the Spark
  version and the default catalog.
- `list_objects()`: `SHOW DATABASES` and `SHOW TABLES IN <database>` through the session —
  metadata only for databases/tables in the current catalog, capped at 10,000 objects. It
  does not enumerate other catalogs with `SHOW CATALOGS`.
- *Not done yet:* job tags (`platybus:<project>:<job>`) for the Spark UI and interrupting a
  read through Connect's `interruptTag` when a run is cancelled. The client reports itself
  with `user_agent=platybus`.
- Errors go through `mask()` (the token can appear in a connection error).

## 6. Sandbox: a local Spark

Unlike Snowflake and Databricks, Spark runs locally, so the plugin adds a **sandbox
service** `spark`: the `apache/spark` image (4.3.0) running `start-connect-server.sh`,
published on `127.0.0.1:18002`. Before the server starts, `spark-sql` creates a
`demo.orders` table (5000 rows with nested columns) in a Hive metastore on the service's
volume, idempotently. "Use sandbox" in the Add source form works out of the box, and the
integration tests run the same image and startup command.

*Later:* configuring the sandbox Spark to see the sandbox S3 and Iceberg REST catalog
(needs the Iceberg runtime and `hadoop-aws` jars in the image), so Spark reads the Iceberg
tables a Platybus project wrote.

## 7. Tests

| Level | What |
|---|---|
| Unit (fake session) | URL parsing (both `sc://` forms, `spark://` rejection), options, masking, SQL building (pushdown, casts, quoting), sessions closed, extracts into DuckLake |
| Integration (`-m integration`, testcontainers) | the sandbox's `apache/spark` Connect server: `test()`, `list_objects()`, type conversions, `full` and timestamp-cursor `incremental` extracts after new rows are inserted in Spark |

## 8. Work breakdown

1. ✅ `platybus-spark`: connector, query building, types, streamed Arrow, unit tests, docs
   page `docs/connectors/spark.md`.
2. ✅ Sandbox service and integration tests.
3. ~~`transfer=staging`~~ — not needed, see section 4.
4. When the warehouse connectors land, extract the shared describe → pushdown → cast base
   (`platybus.connectors.remote`) from ClickHouse, Spark and them.

## Later

- **Thrift Server / Kyuubi** (`hive://`, `kyuubi://`) for clusters without Spark Connect.
- **Spark as a transform engine**: a `platybus-spark` engine that runs `models/` in Spark
  against an Iceberg store — heavy models on a cluster, the rest of Platybus unchanged. A
  separate design, after the connector.
