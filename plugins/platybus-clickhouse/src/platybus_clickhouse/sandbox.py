"""Sandbox service: a local ClickHouse with a small ``events`` table to ingest from."""

from __future__ import annotations

from platybus.sandbox import SANDBOX_PASSWORD, SANDBOX_USER, SandboxInit, SandboxService

CLICKHOUSE_IMAGE = "clickhouse/clickhouse-server:25.8"
#: Host port of the HTTP interface (the connector speaks HTTP).
CLICKHOUSE_PORT = 18123
CLICKHOUSE_DATABASE = "analytics"
EVENTS_ROWS = 5000

# Deterministic rows derived from `numbers()`; inserted only into an empty table, so the
# init can run on every start.
SEED_SQL = f"""\
CREATE TABLE IF NOT EXISTS {CLICKHOUSE_DATABASE}.events
(
    event_id UInt64,
    event_time DateTime('UTC'),
    user_id UInt32,
    event_type LowCardinality(String),
    page String,
    country LowCardinality(String),
    device LowCardinality(String),
    revenue Decimal(10, 2)
)
ENGINE = MergeTree
ORDER BY (event_time, event_id);

INSERT INTO {CLICKHOUSE_DATABASE}.events
SELECT
    number + 1 AS event_id,
    toDateTime('2026-09-01 00:00:00', 'UTC') + toIntervalSecond(number * 517) AS event_time,
    toUInt32(1 + (number * 7919) % 500) AS user_id,
    ['page_view', 'page_view', 'page_view', 'click', 'add_to_cart', 'purchase'][1 + number % 6]
        AS event_type,
    ['/', '/catalog', '/product', '/cart', '/checkout', '/blog'][1 + (number * 13) % 6] AS page,
    ['US', 'DE', 'FR', 'GB', 'NL', 'ES', 'PL', 'BR'][1 + (number * 31) % 8] AS country,
    ['desktop', 'mobile', 'mobile', 'tablet'][1 + (number * 17) % 4] AS device,
    if(number % 6 = 5, toDecimal64(5 + (number * 37) % 200, 2), toDecimal64(0, 2)) AS revenue
FROM numbers({EVENTS_ROWS})
WHERE (SELECT count() FROM {CLICKHOUSE_DATABASE}.events) = 0;
"""

CLICKHOUSE_SERVICE = SandboxService(
    name="clickhouse",
    title="ClickHouse",
    kind="source",
    image=CLICKHOUSE_IMAGE,
    ports={CLICKHOUSE_PORT: 8123},
    environment={
        "CLICKHOUSE_USER": SANDBOX_USER,
        "CLICKHOUSE_PASSWORD": SANDBOX_PASSWORD,
        "CLICKHOUSE_DB": CLICKHOUSE_DATABASE,
    },
    healthcheck=(
        "CMD",
        "clickhouse-client",
        f"--user={SANDBOX_USER}",
        f"--password={SANDBOX_PASSWORD}",
        "--query=SELECT 1",
    ),
    volumes={"clickhouse-data": "/var/lib/clickhouse"},
    init=(
        SandboxInit(
            name="clickhouse-seed",
            image=CLICKHOUSE_IMAGE,
            entrypoint=("clickhouse-client",),
            command=(
                "--host=clickhouse",
                f"--user={SANDBOX_USER}",
                "--multiquery",
                "--queries-file=/init/seed.sql",
            ),
            environment={"CLICKHOUSE_PASSWORD": SANDBOX_PASSWORD},
            files={"seed.sql": SEED_SQL},
        ),
    ),
    description=f"A sample source: database {CLICKHOUSE_DATABASE} with an events table "
    f"({EVENTS_ROWS} rows) to ingest from.",
    endpoints={
        "host": "127.0.0.1",
        "http_port": str(CLICKHOUSE_PORT),
        "user": SANDBOX_USER,
        "database": CLICKHOUSE_DATABASE,
    },
)
