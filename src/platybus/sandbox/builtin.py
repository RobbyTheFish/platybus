"""Sandbox services built into the core: an S3 object store and a Postgres server.

Plugins add their own (an Iceberg REST catalog, ClickHouse, ...) and may depend on these.
Ports are fixed so that presets can be static; they are far from the usual defaults to
avoid clashing with locally installed databases.
"""

from __future__ import annotations

from platybus.sandbox.base import (
    SANDBOX_BUCKET,
    SANDBOX_PASSWORD,
    SANDBOX_REGION,
    SANDBOX_USER,
    SandboxInit,
    SandboxService,
)

S3_PORT = 18333
POSTGRES_PORT = 15432
#: Database of the sandbox Postgres used as a warehouse (store type ``postgres``).
POSTGRES_WAREHOUSE_DB = "warehouse"
#: Database of the sandbox Postgres holding sample source tables to ingest from.
POSTGRES_SOURCE_DB = "shop"
#: Database of the sandbox Postgres holding DuckLake metadata (the ``ducklake`` preset).
POSTGRES_CATALOG_DB = "lake_catalog"

#: How containers of the sandbox reach each other (compose service DNS names).
S3_INTERNAL_ENDPOINT = "http://s3:8333"
#: How the host (and so a locally running hub) reaches the sandbox.
S3_ENDPOINT = f"http://127.0.0.1:{S3_PORT}"

SEAWEEDFS_IMAGE = "chrislusf/seaweedfs:4.47"
POSTGRES_IMAGE = "postgres:16-alpine"
#: A small image with curl for plugin init containers (the built-in services do not use it).
CURL_IMAGE = "curlimages/curl:8.10.1"

#: Settings of a ``ducklake`` store on the sandbox: Parquet files in the sandbox bucket,
#: metadata in the sandbox Postgres. ``{project}`` is replaced by the project's sandbox key
#: (:func:`platybus.stores.base.sandbox_key`): every project gets its own S3 prefix and
#: metadata schema, i.e. its own lake.
DUCKLAKE_STORAGE_URL = (
    f"s3://{SANDBOX_BUCKET}/ducklake/{{project}}/?endpoint={S3_ENDPOINT}&region={SANDBOX_REGION}"
    f"&url_style=path&key_id={SANDBOX_USER}&secret={SANDBOX_PASSWORD}"
)
DUCKLAKE_CATALOG_URL = (
    f"postgres://{SANDBOX_USER}:{SANDBOX_PASSWORD}@127.0.0.1:{POSTGRES_PORT}/{POSTGRES_CATALOG_DB}"
)
DUCKLAKE_METADATA_SCHEMA = "lake_{project}"
#: Database of a ``postgres`` warehouse store on the sandbox, one per project (created by
#: the store on first use).
POSTGRES_PROJECT_DB = "wh_{project}"

# A signed CreateBucket request (curl ships in the SeaweedFS image); 200 (created) and
# 409 (exists) both mean the bucket is there, so the init is idempotent.
_BUCKET_SCRIPT = (
    "for i in $(seq 1 30); do "
    'code=$(curl -s -o /dev/null -w "%{http_code}" --aws-sigv4 '
    f'"aws:amz:{SANDBOX_REGION}:s3" --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" '
    f"-X PUT {S3_INTERNAL_ENDPOINT}/{SANDBOX_BUCKET}); "
    'if [ "$code" = 200 ] || [ "$code" = 409 ]; then '
    f'echo "bucket {SANDBOX_BUCKET} ready"; exit 0; fi; '
    'echo "waiting for S3 (HTTP $code)"; sleep 1; done; '
    f'echo "could not create bucket {SANDBOX_BUCKET}" >&2; exit 1'
)

S3_SERVICE = SandboxService(
    name="s3",
    title="S3 object store (SeaweedFS)",
    kind="storage",
    image=SEAWEEDFS_IMAGE,
    ports={S3_PORT: 8333},
    # These variables create the only (admin) S3 identity; without them SeaweedFS
    # rejects signed requests.
    environment={
        "AWS_ACCESS_KEY_ID": SANDBOX_USER,
        "AWS_SECRET_ACCESS_KEY": SANDBOX_PASSWORD,
    },
    # `weed server -s3`: master + volume + filer + S3 gateway in one container.
    command=("server", "-s3", "-s3.port=8333", "-dir=/data"),
    healthcheck=("CMD", "curl", "-fsS", "-o", "/dev/null", "http://127.0.0.1:8333/healthz"),
    volumes={"s3-data": "/data"},
    init=(
        SandboxInit(
            name="s3-bucket",
            image=SEAWEEDFS_IMAGE,
            entrypoint=("/bin/sh", "-c"),
            command=(_BUCKET_SCRIPT,),
            environment={
                "AWS_ACCESS_KEY_ID": SANDBOX_USER,
                "AWS_SECRET_ACCESS_KEY": SANDBOX_PASSWORD,
            },
        ),
    ),
    description="S3-compatible storage for lakehouse data (DuckLake, Iceberg).",
    endpoints={
        "endpoint": S3_ENDPOINT,
        "bucket": SANDBOX_BUCKET,
        "region": SANDBOX_REGION,
        "access_key_id": SANDBOX_USER,
        "url_style": "path",
    },
)

# Sample source tables of the `shop` database: the jaffle-shop columns plus `updated_at`,
# as `examples/jaffle-shop/pipelines/jaffle_pg.yml` expects. Everything is derived from
# generate_series with integer arithmetic, so the rows are the same on every machine, and
# every statement can be repeated (IF NOT EXISTS / ON CONFLICT DO NOTHING).
POSTGRES_SEED_SQL = f"""\
\\set ON_ERROR_STOP on
SELECT 'CREATE DATABASE {POSTGRES_SOURCE_DB}'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '{POSTGRES_SOURCE_DB}') \\gexec
SELECT 'CREATE DATABASE {POSTGRES_CATALOG_DB}'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '{POSTGRES_CATALOG_DB}') \\gexec
\\connect {POSTGRES_SOURCE_DB}

CREATE TABLE IF NOT EXISTS public.customers (
    id integer PRIMARY KEY,
    first_name text NOT NULL,
    last_name text NOT NULL,
    updated_at timestamp NOT NULL
);
CREATE TABLE IF NOT EXISTS public.orders (
    id integer PRIMARY KEY,
    user_id integer NOT NULL,
    order_date date NOT NULL,
    status text NOT NULL,
    updated_at timestamp NOT NULL
);
CREATE TABLE IF NOT EXISTS public.payments (
    id integer PRIMARY KEY,
    order_id integer NOT NULL,
    payment_method text NOT NULL,
    amount integer NOT NULL,
    updated_at timestamp NOT NULL
);

INSERT INTO public.customers
SELECT i,
       (ARRAY['Michael','Shawn','Kathleen','Jimmy','Katherine','Sarah','Martin','Frank',
              'Jennifer','Henry','Fred','Amy','Steve','Teresa','Amanda','Kimberly','Johnny',
              'Virginia','Anna','Willie'])[1 + (i * 7) % 20],
       chr(65 + (i * 11) % 26) || '.',
       timestamp '2026-01-01 08:00:00' + make_interval(days => (i * 13) % 270)
FROM generate_series(1, 100) AS g(i)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.orders
SELECT i,
       1 + (i * 37 + (i / 7) * 11) % 100,
       date '2026-01-01' + ((i - 1) * 273 / 1000),
       CASE WHEN i > 990 THEN 'placed'
            WHEN i > 970 THEN 'shipped'
            WHEN i % 17 = 0 THEN 'returned'
            WHEN i % 53 = 0 THEN 'return_pending'
            ELSE 'completed' END,
       (date '2026-01-01' + ((i - 1) * 273 / 1000))::timestamp
           + make_interval(hours => 9 + i % 10, mins => (i * 7) % 60)
FROM generate_series(1, 1000) AS g(i)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.payments
SELECT p.id, p.order_id, p.payment_method, p.amount, o.updated_at
FROM (
    SELECT i AS id,
           i AS order_id,
           (ARRAY['credit_card','credit_card','credit_card','bank_transfer','coupon',
                  'gift_card'])[1 + (i * 5) % 6] AS payment_method,
           (5 + (i * 31) % 56) * 100 + (ARRAY[0, 0, 50, 99])[1 + i % 4] AS amount
    FROM generate_series(1, 1000) AS g(i)
    UNION ALL
    -- every fifth order was paid in two parts
    SELECT 1000 + i / 5, i, 'coupon', 500 + (i * 3) % 1500
    FROM generate_series(5, 1000, 5) AS g(i)
) AS p
JOIN public.orders AS o ON o.id = p.order_id
ON CONFLICT (id) DO NOTHING;
"""

POSTGRES_SERVICE = SandboxService(
    name="postgres",
    title="PostgreSQL",
    kind="warehouse",
    image=POSTGRES_IMAGE,
    ports={POSTGRES_PORT: 5432},
    environment={
        "POSTGRES_USER": SANDBOX_USER,
        "POSTGRES_PASSWORD": SANDBOX_PASSWORD,
        "POSTGRES_DB": POSTGRES_WAREHOUSE_DB,
    },
    # TCP (-h), not the socket: the socket answers during the image's first-start
    # bootstrap, before the real server listens.
    healthcheck=(
        "CMD",
        "pg_isready",
        "-h",
        "127.0.0.1",
        "-U",
        SANDBOX_USER,
        "-d",
        POSTGRES_WAREHOUSE_DB,
    ),
    volumes={"postgres-data": "/var/lib/postgresql/data"},
    init=(
        SandboxInit(
            name="postgres-seed",
            image=POSTGRES_IMAGE,
            command=(
                "psql",
                "--no-psqlrc",
                "--quiet",
                "--host=postgres",
                f"--username={SANDBOX_USER}",
                f"--dbname={POSTGRES_WAREHOUSE_DB}",
                "--file=/init/seed.sql",
            ),
            environment={"PGPASSWORD": SANDBOX_PASSWORD},
            files={"seed.sql": POSTGRES_SEED_SQL},
        ),
    ),
    description=f"An empty warehouse database ({POSTGRES_WAREHOUSE_DB}), a sample source "
    f"database ({POSTGRES_SOURCE_DB}: customers, orders, payments) to ingest from, and a "
    f"database for DuckLake metadata ({POSTGRES_CATALOG_DB}).",
    endpoints={
        "host": "127.0.0.1",
        "port": str(POSTGRES_PORT),
        "user": SANDBOX_USER,
        "warehouse_database": POSTGRES_WAREHOUSE_DB,
        "source_database": POSTGRES_SOURCE_DB,
        "catalog_database": POSTGRES_CATALOG_DB,
    },
)

BUILTIN_SERVICES: tuple[SandboxService, ...] = (S3_SERVICE, POSTGRES_SERVICE)
