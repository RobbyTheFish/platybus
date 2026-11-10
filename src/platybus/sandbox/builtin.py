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

#: How containers of the sandbox reach each other (compose service DNS names).
S3_INTERNAL_ENDPOINT = "http://s3:8333"
#: How the host (and so a locally running hub) reaches the sandbox.
S3_ENDPOINT = f"http://127.0.0.1:{S3_PORT}"

SEAWEEDFS_IMAGE = "chrislusf/seaweedfs:4.47"
POSTGRES_IMAGE = "postgres:16-alpine"
CURL_IMAGE = "curlimages/curl:8.10.1"

S3_SERVICE = SandboxService(
    name="s3",
    title="S3 object store (SeaweedFS)",
    kind="storage",
    image=SEAWEEDFS_IMAGE,
    ports={S3_PORT: 8333},
    environment={
        "AWS_ACCESS_KEY_ID": SANDBOX_USER,
        "AWS_SECRET_ACCESS_KEY": SANDBOX_PASSWORD,
    },
    command=("server", "-s3", "-dir=/data"),
    healthcheck=("CMD-SHELL", "wget -q -O /dev/null http://127.0.0.1:9333/cluster/status"),
    volumes={"s3-data": "/data"},
    init=(
        SandboxInit(
            name="s3-bucket",
            image=CURL_IMAGE,
            # A signed CreateBucket; 200 (created) and 409 (exists) are both fine.
            command=(
                "sh",
                "-c",
                "for i in $(seq 1 30); do "
                'code=$(curl -s -o /dev/null -w "%{http_code}" --aws-sigv4 '
                f'"aws:amz:{SANDBOX_REGION}:s3" -u "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" '
                f"-X PUT {S3_INTERNAL_ENDPOINT}/{SANDBOX_BUCKET}); "
                '[ "$code" = 200 ] || [ "$code" = 409 ] && exit 0; sleep 1; done; exit 1',
            ),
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
    },
)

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
    healthcheck=("CMD-SHELL", f"pg_isready -U {SANDBOX_USER} -d {POSTGRES_WAREHOUSE_DB}"),
    volumes={"postgres-data": "/var/lib/postgresql/data"},
    description=f"A warehouse database ({POSTGRES_WAREHOUSE_DB}) and a sample source "
    f"database ({POSTGRES_SOURCE_DB}) to ingest from.",
    endpoints={
        "host": "127.0.0.1",
        "port": str(POSTGRES_PORT),
        "user": SANDBOX_USER,
        "warehouse_database": POSTGRES_WAREHOUSE_DB,
        "source_database": POSTGRES_SOURCE_DB,
    },
)

BUILTIN_SERVICES: tuple[SandboxService, ...] = (S3_SERVICE, POSTGRES_SERVICE)
