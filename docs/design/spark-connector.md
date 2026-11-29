# Design: Apache Spark connector

Status: **proposed**, not implemented. Tracked in [PLAN.md](../PLAN.md) (M8.3) and the
README roadmap. Builds on the warehouse connector design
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
Connect-only client: no JVM, a few MB) pinned to a range that talks to Spark 3.5 and 4.x
servers. Not in `platybus[standard]`.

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
  SQL confs for the session, e.g. `session_conf.spark.sql.ansi.enabled=true`),
  `transfer`, `max_result_mb`, `staging` (see section 4), `timeout`.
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

## 4. Moving the data: Arrow, or staging for big results

Spark Connect returns results to the client as Arrow batches, but the public client API
(`DataFrame.toArrow()`) collects the whole result in client memory before handing it over.
That is fine for dimension tables and incremental deltas, not for a multi-GB initial load.
So the connector has two transfer modes:

| `transfer=` | How | When |
|---|---|---|
| `arrow` (default) | `toArrow()` over Connect, guarded by `max_result_mb` (default 512): the size is estimated from `df.count()` × the schema's width, or the job fails before fetching with "use `transfer=staging`" | small and incremental loads |
| `staging` | Spark writes the result as Parquet to an object-store prefix both sides can reach (`staging=s3://bucket/platybus-staging/`), DuckDB reads it with `read_parquet` into the store, the prefix is deleted afterwards | large full loads |

With `staging`, the Spark cluster needs write access to that prefix (its own credentials
and Hadoop S3A config) and Platybus needs read access (an S3 connection or the project's
storage). A run-scoped sub-prefix (`.../<run_id>/<step>/`) keeps concurrent runs apart and
makes cleanup safe; leftovers of crashed runs are removed by age.

A later improvement is streaming the Arrow batches as they arrive, if the client exposes
it, which would make `arrow` work for any size.

## 5. Test, browse, cost

- `test()`: open a session and read `spark.version`; no job is started. Reports the Spark
  version and the default catalog.
- `list_objects()`: `SHOW CATALOGS`, `SHOW DATABASES`, `SHOW TABLES` through the session —
  metadata only, capped at 10,000 objects.
- Every session gets `spark.app.name` / a job group `platybus:<project>:<job>`, so jobs
  are visible in the Spark UI; long-running reads can be interrupted through Connect's
  `interruptTag` when a run is cancelled.
- Errors go through `mask()` (the token can appear in a connection error).

## 6. Sandbox: a local Spark

Unlike Snowflake and Databricks, Spark runs locally, so the plugin adds a **sandbox
service** `spark`: the `apache/spark` image running `start-connect-server.sh` on
`127.0.0.1:15002`, configured to see the sandbox S3 (SeaweedFS) and the sandbox Iceberg
REST catalog. With a small seed job it holds a `demo` database, so "Use sandbox" in the
Add source form works out of the box, and the same container serves the integration tests.

This also shows the other direction for free: Spark in the sandbox reads the Iceberg tables
a Platybus project wrote, through the shared REST catalog.

## 7. Tests

| Level | What |
|---|---|
| Unit | URL parsing (both `sc://` forms, `spark://` rejection), options, masking, SQL building (pushdown, casts, quoting), size guard |
| Integration (`-m integration`, testcontainers) | the `apache/spark` Connect server: `test()`, `list_objects()`, `full` and `incremental` extracts into DuckLake, `transfer=staging` through SeaweedFS, reading an Iceberg table from the sandbox catalog |

## 8. Work breakdown

1. `platybus-spark`: connector, query building, types, `arrow` transfer with the size
   guard, unit tests, docs page `docs/connectors/spark.md`. ~3 days.
2. Sandbox service and integration tests. ~2 days.
3. `transfer=staging` with cleanup. ~2 days.
4. If the warehouse connectors land first, reuse their shared describe → pushdown → cast
   base (`platybus.connectors.remote`).

## Later

- **Thrift Server / Kyuubi** (`hive://`, `kyuubi://`) for clusters without Spark Connect.
- **Spark as a transform engine**: a `platybus-spark` engine that runs `models/` in Spark
  against an Iceberg store — heavy models on a cluster, the rest of Platybus unchanged. A
  separate design, after the connector.
