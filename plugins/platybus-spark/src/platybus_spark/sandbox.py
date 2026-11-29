"""Sandbox service: a local Spark Connect server with a small ``demo.orders`` table.

The container first runs ``spark-sql`` to create the sample table (idempotent, kept in a
Hive metastore on a volume), then starts the Spark Connect server in the foreground.
"""

from __future__ import annotations

from platybus.sandbox import SandboxService

SPARK_IMAGE = "apache/spark:4.3.0"
#: Host port of the Spark Connect server (the container listens on the default 15002).
SPARK_PORT = 18002
SPARK_DATABASE = "demo"
ORDERS_ROWS = 5000

_CONF = (
    "--conf spark.sql.catalogImplementation=hive "
    "--conf spark.sql.session.timeZone=UTC "
    "--conf spark.ui.enabled=false"
)

# Deterministic rows from range(); CREATE ... IF NOT EXISTS keeps restarts cheap.
SEED_SQL = (
    f"CREATE DATABASE IF NOT EXISTS {SPARK_DATABASE}; "
    f"CREATE TABLE IF NOT EXISTS {SPARK_DATABASE}.orders USING parquet AS SELECT "
    "id + 1 AS order_id, "
    "CAST(1 + (id * 7919) % 500 AS INT) AS customer_id, "
    "element_at(array('placed', 'shipped', 'completed', 'returned'), CAST(1 + id % 4 AS INT)) "
    "AS status, "
    "CAST(5 + (id * 37) % 200 AS DECIMAL(10, 2)) AS amount, "
    "TIMESTAMP'2026-09-01 00:00:00' + make_interval(0, 0, 0, 0, 0, 0, id * 517) AS ordered_at, "
    "named_struct('city', element_at(array('Berlin', 'Paris', 'Madrid', 'Warsaw'), "
    "CAST(1 + (id * 13) % 4 AS INT)), 'zip', lpad(CAST((id * 31) % 99999 AS STRING), 5, '0')) "
    "AS shipping, "
    "array_repeat('sku-' || CAST(1 + id % 50 AS STRING), CAST(1 + id % 3 AS INT)) AS items "
    f"FROM range({ORDERS_ROWS});"
)

STARTUP = (
    f'/opt/spark/bin/spark-sql {_CONF} -e "{SEED_SQL}" '
    f"&& exec /opt/spark/sbin/start-connect-server.sh {_CONF} "
    "--conf spark.connect.grpc.binding.port=15002"
)

SPARK_SERVICE = SandboxService(
    name="spark",
    title="Apache Spark",
    kind="source",
    image=SPARK_IMAGE,
    ports={SPARK_PORT: 15002},
    environment={"SPARK_NO_DAEMONIZE": "1"},
    command=("bash", "-c", STARTUP),
    # opens the port without sending anything (a stray byte is logged as a bad HTTP/2 preface)
    healthcheck=("CMD", "bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/15002"),
    # the image's work dir (owned by the spark user) holds the metastore and the warehouse
    volumes={"spark-data": "/opt/spark/work-dir"},
    description=f"A sample source: Spark Connect with database {SPARK_DATABASE} and an orders "
    f"table ({ORDERS_ROWS} rows, nested columns included) to ingest from.",
    endpoints={
        "url": f"sc://127.0.0.1:{SPARK_PORT}?database={SPARK_DATABASE}",
        "host": "127.0.0.1",
        "port": str(SPARK_PORT),
        "database": SPARK_DATABASE,
    },
)
