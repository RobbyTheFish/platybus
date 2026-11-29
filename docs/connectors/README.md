# Connectors

A connection is a URL in `connections.yml` (or created in the UI). The scheme picks the
connector; every connector is a plugin, so install the one you need
(`pip install platybus-postgres`, or `platybus[standard]` / `platybus[all]`).

| Source | Schemes | Plugin |
|---|---|---|
| [PostgreSQL](postgres.md) | `postgres://`, `postgresql://` | `platybus-postgres` |
| [MySQL / MariaDB](mysql.md) | `mysql://`, `mariadb://` | `platybus-mysql` |
| [SQLite](sqlite.md) | `sqlite://` | `platybus-sqlite` |
| [ClickHouse](clickhouse.md) | `clickhouse://`, `clickhouses://`, `clickhouse+http(s)://` | `platybus-clickhouse` |
| [Apache Spark](spark.md) | `sc://` (Spark Connect) | `platybus-spark` |
| [S3](s3.md) | `s3://` | `platybus-files` |
| [Google Cloud Storage](gs.md) | `gs://`, `gcs://` | `platybus-files` |
| [HTTP(S)](https.md) | `https://`, `http://` | `platybus-files` |
| [Local files](file.md) | `file://` | `platybus-files` |

Secrets in a URL are written as `${ENV_VAR}` and resolved from `.env` or the environment;
they are masked in logs, the API and the UI. How connections are used by ingestion jobs:
[pipelines](../pipelines.md). Writing a connector of your own: [plugins](../plugins/README.md).
